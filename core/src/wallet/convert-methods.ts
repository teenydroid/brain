// web3_swap_*, web3_bridge_*, web3_dapp_*: quote a swap or bridge from LI.FI
// or deBridge (routes/), or a generic EVM contract call; then, on
// `confirmed: true`, sign the unsigned transaction in the core and send it.
//
// As in OpenHuman, the core applies no cap to these: hands/wallet (convert.py,
// buy.py) checks every quote and holds its own caps before it ever asks for
// an execute. What the core adds is plumbing it can verify itself: a quote is
// single-use and expires, the transaction is signed only by the wallet's own
// primary account for a chain the wallet supports, an EVM transaction goes
// only to a contract this wallet knows (LI.FI's diamond or deBridge's) and
// sends no native value beyond the confirmed input and the flat fee the
// provider's own answer stated, a Solana transaction is simulated before it
// is signed and takes no more from the signing account than the confirmed
// input and that flat fee, and every attempt is written to the ledger
// (kinds swap/bridge/dapp, never counted against the transfer caps) before
// anything is signed.
import { createHash } from "node:crypto";
import type { CoreContext, RpcMethods } from "../server/types.js";
import { evmPrivateKey, solanaKeypair } from "./derive.js";
import { type EvmNetworkInfo, evmNetwork, evmNetworkByChainId } from "./endpoints.js";
import { PolicyRefusal, fail, refusal } from "./errors.js";
import * as evm from "./evm-chain.js";
import { type LedgerRecord, recordBroadcast } from "./ledger.js";
import { alreadyAttempted, alreadyAttemptedMessage, RPC_ORIGIN } from "./policy.js";
import { backendAnswer } from "./routes/index.js";
import { isRecord } from "./routes/types.js";
import type { ConvertQuote, Runtime } from "./runtime.js";
import * as sol from "./solana-chain.js";
import { isPrimary, loadState, withSeed } from "./store.js";
import { WALLET_NOT_CONFIGURED_MESSAGE } from "./store.js";
import { bigintOf, hexToBytes, newId, requireConfirmed, requireStr } from "./util.js";

/** The id the wallet module (after deBridge) gives Solana. */
const SOLANA_CHAIN_ID = "7565164";
/** How the wallet module names native SOL as a swap or bridge input (hands/wallet chains.py SOL_NATIVE). */
const SOL_NATIVE = "11111111111111111111111111111111";
/**
 * The contracts hands/wallet (chains.py DEBRIDGE_EVM_CONTRACTS) lets an approval name without a quote of ours
 * naming them: DlnSource, and the deBridge router a same-chain swap goes through. LI.FI's spender is never
 * pinned here: it is whatever `tx.to` a live LI.FI quote of ours returned.
 */
const PINNED_SPENDERS = new Set(["0xef4fb24ad0916217251f553c0596f8edc630eb66", "0x663dc15d3c1ac63ff12e45ab68fea3f0a883c251"]);
/**
 * LI.FI's diamond, the only contract a LI.FI EVM transaction may go to (hands/wallet lifi.py DIAMOND: the same
 * address on every network the wallet knows). A swap or bridge transaction to anything else — neither the diamond
 * nor a pinned deBridge contract — is not signed, whoever's quote it arrived in.
 */
const PROVIDER_CONTRACTS = new Set([...PINNED_SPENDERS, "0x1231deb6f5749ef6ce6943a275a1d3e7486f4eae"]);
const APPROVE_SELECTOR = "0x095ea7b3";
const QUOTE_TTL_MS = 90_000;
const DAPP_TTL_MS = 120_000;

type Params = Record<string, unknown>;

const text = (v: unknown): string | undefined => (typeof v === "string" ? v : typeof v === "number" && Number.isSafeInteger(v) ? String(v) : undefined);
const fingerprint = (encrypted: string): string => createHash("sha256").update(encrypted).digest("hex");

function chainOf(id: string | undefined): { signingChain: "solana" | "evm"; evmChainId?: number } {
  if (id === undefined || !/^\d+$/.test(id)) throw fail("invalid params: the chain id is not a number");
  if (id === SOLANA_CHAIN_ID) return { signingChain: "solana" };
  const network = evmNetworkByChainId(id);
  if (!network) throw fail(`the wallet has no account on chain ${id}`);
  return { signingChain: "evm", evmChainId: network.chainId };
}

function txOf(answer: unknown): ConvertQuote["tx"] {
  const quote = isRecord(answer) ? answer : {};
  const tx = quote.tx;
  if (!isRecord(tx)) throw fail("the provider's quote carries no transaction");
  return {
    ...(typeof tx.to === "string" ? { to: tx.to } : {}),
    ...(typeof tx.data === "string" ? { data: tx.data } : {}),
    ...(tx.value !== undefined ? { value: String(tx.value) } : {}),
  };
}

/** The flat fee in the native coin the provider's answer states (deBridge's `fixFee`), as raw units (wei, or lamports on Solana), when it states one. A stated fee that is not a whole number refuses the quote: reading it as "no fee" would leave a native-input transaction's debit or value unbounded above. */
function feeOf(answer: unknown): string | undefined {
  if (!isRecord(answer)) return undefined;
  const fee = answer.fixFee;
  if (fee === undefined || fee === null) return undefined;
  const parsed = bigintOf(String(fee));
  if (parsed === undefined) throw fail("the provider's quote states a flat fee (`fixFee`) that is not a whole number; the quote was refused");
  return parsed.toString();
}

export function convertMethods(rt: Runtime): RpcMethods {
  const methods: RpcMethods = {};

  const own = (ctx: CoreContext, chain: "solana" | "evm"): string => {
    const state = loadState(ctx);
    if (!state) throw fail(WALLET_NOT_CONFIGURED_MESSAGE);
    const found = state.accounts.find((a) => a.chain === chain && isPrimary(a))?.address;
    if (!found) throw fail(`no wallet account derived for chain '${chain}'`);
    return found;
  };

  const walletNow = (ctx: CoreContext): string => {
    const state = loadState(ctx);
    if (!state) throw fail(WALLET_NOT_CONFIGURED_MESSAGE);
    return fingerprint(state.encryptedMnemonic);
  };

  /** EXPECTED is the wallet the quote was requested for (read before the provider call); a replaced wallet voids it. */
  const store = (
    ctx: CoreContext,
    quote: Omit<ConvertQuote, "quoteId" | "stateDir" | "wallet" | "createdAtMs" | "expiresAtMs">,
    ttl: number,
    expected: string,
  ): ConvertQuote => {
    const state = loadState(ctx);
    if (!state) throw fail(WALLET_NOT_CONFIGURED_MESSAGE);
    if (fingerprint(state.encryptedMnemonic) !== expected) throw fail("the wallet changed while the quote was requested; request it again");
    const now = rt.now();
    const full: ConvertQuote = {
      ...quote,
      quoteId: newId("q-"),
      stateDir: ctx.stateDir,
      wallet: fingerprint(state.encryptedMnemonic),
      createdAtMs: now,
      expiresAtMs: now + ttl,
    };
    rt.converts.put(full, now);
    return full;
  };

  methods.web3_swap_quote = async (params, ctx) => {
    const body: Params = { ...params };
    const chain = chainOf(text(body.chainId));
    const requestedFor = walletNow(ctx);
    // Defaults the module filled: the wallet's own address on this chain.
    for (const field of ["senderAddress", "tokenOutRecipient"]) {
      if (body[field] === undefined || body[field] === null || body[field] === "") body[field] = own(ctx, chain.signingChain);
    }
    if (body.slippage === undefined || body.slippage === null || body.slippage === "") body.slippage = "auto";
    const answer = await backendAnswer(ctx.env, rt.deps, { kind: "swap", body });
    const fee = feeOf(answer);
    const quote = store(
      ctx,
      {
        kind: "swap",
        signingChain: chain.signingChain,
        ...(chain.evmChainId !== undefined ? { evmChainId: chain.evmChainId } : {}),
        tx: txOf(answer),
        ...(fee !== undefined ? { nativeFeeRaw: fee } : {}),
        summary: {
          fromToken: String(body.tokenIn ?? ""),
          toToken: String(body.tokenOut ?? ""),
          amountRaw: String(body.tokenInAmount ?? "0"),
          toAddress: String(body.tokenOutRecipient ?? ""),
        },
      },
      QUOTE_TTL_MS,
      requestedFor,
    );
    return envelope(quote, answer);
  };

  methods.web3_bridge_quote = async (params, ctx) => {
    const body: Params = { ...params };
    const chain = chainOf(text(body.srcChainId));
    const requestedFor = walletNow(ctx);
    const answer = await backendAnswer(ctx.env, rt.deps, { kind: "bridge", body });
    const fee = feeOf(answer);
    const quote = store(
      ctx,
      {
        kind: "bridge",
        signingChain: chain.signingChain,
        ...(chain.evmChainId !== undefined ? { evmChainId: chain.evmChainId } : {}),
        tx: txOf(answer),
        ...(fee !== undefined ? { nativeFeeRaw: fee } : {}),
        summary: {
          fromToken: String(body.srcChainTokenIn ?? ""),
          toToken: String(body.dstChainTokenOut ?? ""),
          amountRaw: String(body.srcChainTokenInAmount ?? "0"),
          toAddress: String(body.dstChainTokenOutRecipient ?? ""),
        },
      },
      QUOTE_TTL_MS,
      requestedFor,
    );
    return envelope(quote, answer);
  };

  methods.web3_swap_routes = async (_params, ctx) => backendAnswer(ctx.env, rt.deps, { kind: "routes" });
  methods.web3_bridge_routes = methods.web3_swap_routes;

  methods.web3_dapp_call = async (params, ctx) => {
    for (const k of Object.keys(params)) {
      if (!["contractAddress", "calldata", "valueRaw", "evmNetwork"].includes(k)) throw fail(`invalid params: web3_dapp_call does not take ${k}`);
    }
    const network = evmNetwork(typeof params.evmNetwork === "string" ? params.evmNetwork : undefined);
    if (!network) throw fail("invalid params: evmNetwork is not a known network");
    const contract = requireStr(params, "contractAddress").trim();
    if (!evm.isEvmAddress(contract)) throw fail("invalid params: contractAddress is not a valid EVM address");
    const calldata = requireStr(params, "calldata").trim();
    try {
      hexToBytes(calldata);
    } catch {
      throw fail("invalid params: calldata is not hex");
    }
    const valueRaw = params.valueRaw === undefined ? "0" : String(params.valueRaw);
    if (bigintOf(valueRaw) === undefined) throw fail("invalid params: valueRaw is a whole number of wei");
    own(ctx, "evm");
    checkApproval(rt, network, contract, calldata, valueRaw);
    const quote = store(
      ctx,
      {
        kind: "dapp",
        signingChain: "evm",
        evmChainId: network.chainId,
        tx: { to: contract, data: calldata.startsWith("0x") ? calldata : `0x${calldata}`, value: valueRaw },
        summary: { fromToken: "", toToken: "", amountRaw: valueRaw, toAddress: contract },
      },
      DAPP_TTL_MS,
      walletNow(ctx),
    );
    return {
      quoteId: quote.quoteId,
      kind: "dapp",
      signingChain: "evm",
      evmNetwork: network.id,
      expiresAtMs: quote.expiresAtMs,
      quote: { contractAddress: contract, calldata, valueRaw },
    };
  };

  const execute = (kind: ConvertQuote["kind"]) => async (params: Params, ctx: CoreContext): Promise<unknown> => {
    for (const k of Object.keys(params)) {
      if (k !== "quoteId" && k !== "confirmed") throw fail(`invalid params: web3_${kind}_execute does not take ${k}`);
    }
    requireConfirmed(params);
    const quoteId = requireStr(params, "quoteId");
    const state = loadState(ctx);
    if (!state) throw fail(WALLET_NOT_CONFIGURED_MESSAGE);
    const held = rt.converts.peek(quoteId);
    if (!held || held.kind !== kind || held.stateDir !== ctx.stateDir || held.wallet !== fingerprint(state.encryptedMnemonic)) {
      throw fail("prepared quote is unavailable or expired");
    }
    const now = rt.now();
    rt.converts.take(quoteId);
    if (held.expiresAtMs <= now) throw refusal("quote_expired", `the quote expired at ${held.expiresAtMs} (now ${now}); prepare it again`);
    // An approval is good only while the swap or bridge quote that justified it is still live: the same test as at prepare.
    if (held.kind === "dapp") {
      const network = evmNetworkByChainId(held.evmChainId ?? -1);
      if (!network) throw fail("the quote names an EVM chain this wallet does not use");
      checkApproval(rt, network, held.tx.to ?? "", held.tx.data ?? "", held.tx.value ?? "0");
    }
    const ledger = rt.ledger(ctx);
    const base = (status: LedgerRecord["status"], extra: Partial<LedgerRecord> = {}): LedgerRecord => ({
      id: newId(),
      quoteId: held.quoteId,
      createdAtMs: now,
      updatedAtMs: now,
      origin: RPC_ORIGIN.label,
      originClass: RPC_ORIGIN.class,
      // The core's transfer caps do not govern this path; the record says so.
      policyApplied: false,
      chain: held.signingChain,
      assetSymbol: held.kind,
      ...(held.summary.fromToken ? { tokenAddress: held.summary.fromToken } : {}),
      toAddress: held.summary.toAddress,
      amountRaw: held.summary.amountRaw,
      status,
      kind: held.kind,
      ...extra,
    });
    let record: LedgerRecord;
    try {
      record = await ledger.reserve((records) => {
        // The clock after the ledger lock: a quote that expired while this waited is refused before anything is signed.
        const reservedAt = rt.now();
        if (held.expiresAtMs <= reservedAt) {
          throw refusal("quote_expired", `the quote expired at ${held.expiresAtMs} (now ${reservedAt}); prepare it again`);
        }
        const earlier = alreadyAttempted(records, held.quoteId);
        if (earlier) throw refusal("already_attempted", alreadyAttemptedMessage(held.quoteId, earlier.status, false));
        return base("pending", { createdAtMs: reservedAt, updatedAtMs: reservedAt });
      });
    } catch (error) {
      if (error instanceof PolicyRefusal) await ledger.put(base("refused", { error: error.detail })).catch(() => undefined);
      throw error;
    }
    let hash: string;
    try {
      hash = await signAndSend(rt, ctx, held);
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      await ledger.put({ ...record, status: "in_doubt", error: message.slice(0, 300), updatedAtMs: Math.max(now, rt.now()) }).catch(() => undefined);
      throw error;
    }
    const recorded = await recordBroadcast(ledger, record, hash, Math.max(now, rt.now()));
    if (!recorded) {
      ctx.log("error", "wallet conversion was sent but the ledger update failed; the record stays pending", { quoteId: held.quoteId, recordId: record.id, transactionHash: hash });
    }
    return { quoteId: held.quoteId, kind: held.kind, transactionHash: hash, ...(recorded ? {} : { ledgerUpdateFailed: true }) };
  };

  methods.web3_swap_execute = execute("swap");
  methods.web3_bridge_execute = execute("bridge");
  methods.web3_dapp_execute = execute("dapp");

  return methods;
}

/**
 * The one thing a dapp call may be: an exact ERC-20 `approve(spender, amount)` on the network's USDC, no value,
 * to a spender we can account for. Anything else (a transfer, an unlimited allowance, another token or contract,
 * an unknown spender) is refused before it is stored, so there is nothing to execute.
 *
 * A spender is accounted for when a live swap or bridge quote of this wallet, on this chain, has it as `tx.to`, or it is one
 * of the pinned deBridge contracts; and in both cases the amount is no more than that live quote's input.
 */
function checkApproval(rt: Runtime, network: EvmNetworkInfo, contract: string, calldata: string, valueRaw: string): void {
  const no = (why: string): never => {
    throw refusal("instruction_not_allowed", `a dapp call may only approve USDC for a swap or bridge contract: ${why}`);
  };
  if (contract.toLowerCase() !== network.usdc.toLowerCase()) no(`${contract} is not the USDC on ${network.id}`);
  if (BigInt(valueRaw) !== 0n) no("it sends value");
  const data = (calldata.startsWith("0x") ? calldata : `0x${calldata}`).toLowerCase();
  if (!data.startsWith(APPROVE_SELECTOR)) no("it is not approve(spender, amount)");
  if (!/^0x095ea7b3[0-9a-f]{128}$/.test(data)) no("approve(spender, amount) takes exactly two 32-byte arguments");
  const word = data.slice(10, 74);
  if (!word.startsWith("0".repeat(24))) no("the spender is not an address");
  const spender = `0x${word.slice(24)}`;
  const amount = BigInt(`0x${data.slice(74)}`);
  if (amount >= 1n << 255n) no("an unlimited allowance is never signed");
  // Every spender, pinned or not, is bound by the swap or bridge quote about to be executed: a live quote of this wallet
  // on this chain whose input is this USDC, and whose input is at least the allowance. A quote names a spender as its
  // `tx.to`; a pinned deBridge contract is accepted for any such quote. There is no quote-free approval.
  const covered = rt.converts.live(rt.now()).some(
    (q) =>
      (q.kind === "swap" || q.kind === "bridge") &&
      q.signingChain === "evm" &&
      q.evmChainId === network.chainId &&
      q.summary.fromToken.toLowerCase() === network.usdc.toLowerCase() &&
      // The spender must be the contract this very quote calls (`tx.to`); a pinned deBridge contract only counts when the
      // covering quote itself goes through a pinned contract, so an unrelated quote cannot vouch for it.
      (q.tx.to?.toLowerCase() === spender || (PINNED_SPENDERS.has(spender) && PINNED_SPENDERS.has(q.tx.to?.toLowerCase() ?? ""))) &&
      amount <= (bigintOf(q.summary.amountRaw) ?? 0n),
  );
  if (!covered) {
    const known = PINNED_SPENDERS.has(spender) || rt.converts.live(rt.now()).some((q) => q.tx.to?.toLowerCase() === spender);
    no(
      known
        ? `${amount} of USDC for ${spender} is not covered by a live swap or bridge quote (there is none, or its input is smaller)`
        : `${spender} is neither the contract of a live quote nor a pinned deBridge contract`,
    );
  }
}

/** The placeholders providers use for a chain's native coin. */
function isNativeToken(token: string): boolean {
  const t = token.trim().toLowerCase();
  return t === "0x0000000000000000000000000000000000000000" || t === "0xeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee";
}

function envelope(quote: ConvertQuote, answer: unknown): Record<string, unknown> {
  return {
    quoteId: quote.quoteId,
    kind: quote.kind,
    signingChain: quote.signingChain,
    expiresAtMs: quote.expiresAtMs,
    quote: answer,
  };
}

async function signAndSend(rt: Runtime, ctx: CoreContext, quote: ConvertQuote): Promise<string> {
  return withSeed(ctx, async (seed, state) => {
    // The wallet may have been replaced while this waited; the quote is good only for the wallet it was prepared for.
    if (quote.wallet !== fingerprint(state.encryptedMnemonic)) throw fail("the wallet changed after the quote was prepared; prepare it again");
    if (quote.signingChain === "solana") {
      const account = state.accounts.find((a) => a.chain === "solana" && isPrimary(a));
      if (!account) throw fail("no wallet account derived for chain 'solana'");
      const data = quote.tx.data;
      if (!data) throw fail("the quote's transaction carries no data");
      const keypair = solanaKeypair(seed, account.derivationPath);
      const rpc = rt.solana(ctx);
      // A provider's Solana transaction is simulated before it is signed, and refused unless what it takes from
      // the signing account is no more than the confirmed input (plus the flat fee the provider's answer stated).
      const confirmed = bigintOf(quote.summary.amountRaw);
      if (confirmed === undefined) throw fail("the quote does not say how much was confirmed; it was not sent");
      const fromToken = quote.summary.fromToken.trim();
      const nativeInput = fromToken === SOL_NATIVE || fromToken === sol.WRAPPED_SOL_MINT;
      if (!nativeInput && !sol.isSolanaAddress(fromToken)) throw fail("the quote does not name its input token; it was not sent");
      const fee = quote.nativeFeeRaw === undefined ? undefined : bigintOf(quote.nativeFeeRaw);
      const wire = await sol.signProviderTransaction(rpc, keypair, hexToBytes(data), {
        ...(nativeInput ? {} : { inputMint: fromToken }),
        amountRaw: confirmed,
        ...(fee !== undefined ? { nativeFeeRaw: fee } : {}),
      });
      return sol.sendTransaction(rpc, wire);
    }
    const network = evmNetworkByChainId(quote.evmChainId ?? -1);
    if (!network) throw fail("the quote names an EVM chain this wallet does not use");
    const account = state.accounts.find((a) => a.chain === "evm" && isPrimary(a));
    if (!account) throw fail("no wallet account derived for chain 'evm'");
    const { to, data, value } = quote.tx;
    if (!to || !evm.isEvmAddress(to)) throw fail("the quote's transaction has no valid `to`");
    const wei = bigintOf(value ?? "0");
    if (wei === undefined) throw fail("the quote's transaction value is not a number");
    // A provider's transaction is signed only for what was confirmed: it goes to a contract this wallet knows, and
    // the native value it sends is the confirmed input (nothing, for a token input) plus at most the flat fee the
    // provider's own answer stated. A dapp call's transaction is built here, not by a provider, and checkApproval
    // has already bound it, so it is not checked again.
    if (quote.kind !== "dapp") {
      if (!PROVIDER_CONTRACTS.has(to.toLowerCase())) {
        throw fail("the quote's transaction does not go to a contract this wallet knows (LI.FI's diamond or deBridge's contracts); it was not sent");
      }
      const confirmed = bigintOf(quote.summary.amountRaw);
      if (confirmed === undefined) throw fail("the quote does not say how much was confirmed; it was not sent");
      const base = isNativeToken(quote.summary.fromToken) ? confirmed : 0n;
      const fee = quote.nativeFeeRaw === undefined ? undefined : bigintOf(quote.nativeFeeRaw);
      if (wei < base) throw fail("the quote's transaction would send less native value than the confirmed amount; it was not sent");
      // A bridge paying in the native coin whose answer stated no flat fee may carry a provider fee the core
      // cannot price (hands bounds it against its loss caps); every other case is bounded here.
      const bounded = quote.kind === "swap" || fee !== undefined || base === 0n;
      if (bounded && wei > base + (fee ?? 0n)) {
        throw fail("the quote's transaction would send more native value than the confirmed amount; it was not sent");
      }
    }
    const key = evmPrivateKey(seed, account.derivationPath);
    const rpc = rt.evm(ctx, network);
    return evm.signAndBroadcast(rpc, key, network.chainId, { to, value: wei, data: data ?? "0x" });
  });
}
