// Solana: balances, transfers, status, and signing a provider's transaction.
import {
  ASSOCIATED_TOKEN_PROGRAM_ID,
  TOKEN_PROGRAM_ID,
  createAssociatedTokenAccountIdempotentInstruction,
  createTransferCheckedInstruction,
  getAssociatedTokenAddressSync,
} from "@solana/spl-token";
import { type Keypair, PublicKey, SystemProgram, Transaction, VersionedTransaction } from "@solana/web3.js";
import type { SolanaRpc } from "./rpc.js";
import { MAX_NATIVE_DEBIT_LAMPORTS, TOKEN_2022_PROGRAM, TOKEN_PROGRAM, decodeTransaction, simulate, type SimulationReport } from "./solana-program.js";

export const LAMPORTS_DECIMALS = 9;
export const USDC_DECIMALS = 6;
/** The most flat fee (lamports) a provider's own answer may add to what a transaction may take: 0.05 SOL. */
export const MAX_PROVIDER_FEE_LAMPORTS = 50_000_000n;
/** Wrapped SOL: the mint a native-input swap debits once the SOL is wrapped. */
export const WRAPPED_SOL_MINT = "So11111111111111111111111111111111111111112";

export function isSolanaAddress(text: string): boolean {
  try {
    const key = new PublicKey(text);
    return key.toBase58() === text;
  } catch {
    return false;
  }
}

export async function solBalance(rpc: SolanaRpc, address: string): Promise<bigint> {
  const answer = await rpc.callExact<{ value: string | number }>("getBalance", [address, { commitment: "confirmed" }], ["value"]);
  return BigInt(answer.value);
}

async function latestBlockhash(rpc: SolanaRpc): Promise<string> {
  const answer = await rpc.call<{ value: { blockhash: string } }>("getLatestBlockhash", [{ commitment: "confirmed" }]);
  return answer.value.blockhash;
}

/** A signed legacy transfer of SOL (no MINT) or an SPL token (USDC, 6 decimals) to TO. Returns wire bytes. */
export async function buildSignedTransfer(
  rpc: SolanaRpc,
  payer: Keypair,
  to: string,
  amount: bigint,
  mint?: string,
): Promise<Uint8Array> {
  const recipient = new PublicKey(to);
  const tx = new Transaction({ feePayer: payer.publicKey, recentBlockhash: await latestBlockhash(rpc) });
  if (mint === undefined) {
    if (amount > 0xffffffffffffffffn) throw new Error("amount does not fit in a u64");
    tx.add(SystemProgram.transfer({ fromPubkey: payer.publicKey, toPubkey: recipient, lamports: amount }));
  } else {
    const mintKey = new PublicKey(mint);
    const source = getAssociatedTokenAddressSync(mintKey, payer.publicKey, false, TOKEN_PROGRAM_ID, ASSOCIATED_TOKEN_PROGRAM_ID);
    const destination = getAssociatedTokenAddressSync(mintKey, recipient, true, TOKEN_PROGRAM_ID, ASSOCIATED_TOKEN_PROGRAM_ID);
    tx.add(
      createAssociatedTokenAccountIdempotentInstruction(payer.publicKey, destination, recipient, mintKey, TOKEN_PROGRAM_ID, ASSOCIATED_TOKEN_PROGRAM_ID),
      createTransferCheckedInstruction(source, mintKey, destination, payer.publicKey, amount, USDC_DECIMALS, [], TOKEN_PROGRAM_ID),
    );
  }
  tx.sign(payer);
  return new Uint8Array(tx.serialize());
}

/** Broadcast a signed transaction; returns the signature the node reports. */
export async function sendTransaction(rpc: SolanaRpc, wire: Uint8Array): Promise<string> {
  return rpc.call<string>("sendTransaction", [Buffer.from(wire).toString("base64"), { encoding: "base64", preflightCommitment: "confirmed" }]);
}

/** What a provider's transaction may take from the signing account: the confirmed input, and nothing else. */
export interface ProviderExpectation {
  /** The input token's mint; undefined when the input is native SOL. */
  inputMint?: string;
  /** The confirmed input amount, in the input token's raw units (lamports for native SOL). */
  amountRaw: bigint;
  /** The flat fee in lamports the provider's answer stated (deBridge's `fixFee`), when it stated one. */
  nativeFeeRaw?: bigint;
}

/**
 * Refuse unless the simulation succeeded and takes no more than EXPECTED: no token debit beyond the confirmed
 * input (wrapped SOL stands in for a native input), and no SOL beyond the confirmed input plus the flat fee the
 * provider stated and the usual room for the network fee and rent.
 */
export function checkProviderSimulation(report: SimulationReport, expected: ProviderExpectation): void {
  if (report.err !== undefined && report.err !== null) {
    throw new Error("the quote's transaction fails in simulation; it was not sent");
  }
  const fee = expected.nativeFeeRaw ?? 0n;
  // The provider states this fee itself, so it is bounded on its own: a compromised provider cannot widen the limit by inflating it.
  if (fee > MAX_PROVIDER_FEE_LAMPORTS) {
    throw new Error("the provider's flat fee is above what I accept for one transaction; it was not sent");
  }
  const nativeLimit = (expected.inputMint === undefined ? expected.amountRaw : 0n) + MAX_NATIVE_DEBIT_LAMPORTS + fee;
  if (BigInt(report.nativeDebitLamports) > nativeLimit) {
    throw new Error("the quote's transaction would take more SOL than the confirmed amount; it was not sent");
  }
  const allowedMint = expected.inputMint ?? WRAPPED_SOL_MINT;
  for (const debit of report.debits) {
    if (debit.mint !== allowedMint) {
      throw new Error(`the quote's transaction would debit mint ${debit.mint}, which is not the confirmed input; it was not sent`);
    }
    // For a native input the confirmed amount is already spent as native SOL above: wrapped SOL taken on top would be a second
    // spend, so it has no allowance of its own beyond what the native limit leaves.
    if (expected.inputMint === undefined) {
      if (BigInt(report.nativeDebitLamports) + BigInt(debit.amountRaw) > nativeLimit) {
        throw new Error("the quote's transaction would take the confirmed SOL amount twice (native and wrapped); it was not sent");
      }
    } else if (BigInt(debit.amountRaw) > expected.amountRaw) {
      throw new Error("the quote's transaction would debit more of the input token than the confirmed amount; it was not sent");
    }
  }
}

/**
 * Sign a provider's transaction (LI.FI or deBridge, hex of the wire bytes):
 * the signer must be its fee payer and its first required signer. The
 * blockhash is refreshed first, since a quote can sit for a while. The
 * refreshed transaction is then simulated and refused unless what it takes
 * from the signing account is no more than EXPECTED, so a provider's
 * transaction is signed only for what was confirmed.
 */
export async function signProviderTransaction(rpc: SolanaRpc, signer: Keypair, wire: Uint8Array, expected: ProviderExpectation): Promise<Uint8Array> {
  const tx = VersionedTransaction.deserialize(wire);
  const message = tx.message;
  const payer = message.staticAccountKeys[0];
  if (!payer || !payer.equals(signer.publicKey)) throw new Error("the quote's transaction does not name the signing account as its fee payer");
  if (message.header.numRequiredSignatures !== 1) {
    throw new Error("the quote's transaction needs signers other than the signing account");
  }
  message.recentBlockhash = await latestBlockhash(rpc);
  const unsigned = tx.serialize();
  // Measure every token account the signer holds, not only the ones the message names statically: a provider's
  // transaction loads the rest through address lookup tables, and a debit there is still the signer's money.
  const accountKeys = [...decodeTransaction(unsigned).accountKeys];
  for (const program of [TOKEN_PROGRAM, TOKEN_2022_PROGRAM]) {
    const answer = await rpc.call<{ value?: Array<{ pubkey?: string }> }>("getTokenAccountsByOwner", [
      signer.publicKey.toBase58(),
      { programId: program },
      { encoding: "base64", commitment: "confirmed" },
    ]);
    if (!Array.isArray(answer.value)) throw new Error("getTokenAccountsByOwner returned no value list");
    for (const row of answer.value) {
      if (typeof row.pubkey !== "string") throw new Error("getTokenAccountsByOwner row has no pubkey");
      accountKeys.push(new PublicKey(row.pubkey).toBytes());
    }
  }
  const report = await simulate(rpc, unsigned, signer.publicKey.toBytes(), accountKeys);
  checkProviderSimulation(report, expected);
  tx.sign([signer]);
  return tx.serialize();
}

export type TxState = "confirmed" | "failed" | "pending";

export async function signatureStatus(rpc: SolanaRpc, signature: string): Promise<{ state: TxState; slot?: number }> {
  const answer = await rpc.call<{ value: Array<{ slot?: number; err?: unknown; confirmationStatus?: string } | null> }>("getSignatureStatuses", [
    [signature],
    { searchTransactionHistory: true },
  ]);
  const status = answer.value[0];
  if (!status) return { state: "pending" };
  if (status.err !== null && status.err !== undefined) return { state: "failed", ...(status.slot !== undefined ? { slot: status.slot } : {}) };
  const done = status.confirmationStatus === "confirmed" || status.confirmationStatus === "finalized";
  return { state: done ? "confirmed" : "pending", ...(status.slot !== undefined ? { slot: status.slot } : {}) };
}
