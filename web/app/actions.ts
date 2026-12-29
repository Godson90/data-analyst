"use server";

import { cookies } from "next/headers";
import { revalidatePath } from "next/cache";
import {
  ApiError,
  postAssignment,
  postDossierRun,
  postDisposition,
  postNote,
  postIndependence,
  postReferral,
  postResolution,
  postReviewNote,
  postVerification,
  postWorkpaper,
  type CaseDetail,
  type CaseState,
  type Verdict,
  type WorkpaperView,
} from "@/lib/api";
import { DEV_USER_COOKIE, devTokens } from "@/lib/session";

/** Dev only: remember which dev user the server should act as. A no-op outside dev. */
export async function switchDevUser(userId: string): Promise<void> {
  const tokens = devTokens(); // null unless APP_ENV === "dev" and DEV_TOKENS is set
  if (!tokens || !Object.hasOwn(tokens, userId)) return;
  (await cookies()).set(DEV_USER_COOKIE, userId, { httpOnly: true, sameSite: "lax", path: "/" });
  revalidatePath("/", "layout");
}

export type Failure = { ok: false; status: number; message: string };
export type ActionResult = { ok: true; case: CaseDetail } | Failure;

const SAVE_FAILED = "The change could not be saved.";

function failure(e: unknown): Failure {
  return e instanceof ApiError
    ? { ok: false, status: e.status, message: e.detail ?? SAVE_FAILED }
    : { ok: false, status: 0, message: SAVE_FAILED };
}

function refresh(id: string) {
  revalidatePath(`/cases/${id}`);
  revalidatePath("/queue");
  revalidatePath("/");
  revalidatePath("/", "layout"); // the sidebar's My-queue count
}

/**
 * Run one case mutation against the API (which does every permission check and the
 * audit write) and refresh the pages that show the case, success or not: a 409 means
 * someone else changed it, so the fresh state is wanted either way.
 */
async function mutate(id: string, call: () => Promise<CaseDetail>): Promise<ActionResult> {
  let result: ActionResult;
  try {
    result = { ok: true, case: await call() };
  } catch (e) {
    result = failure(e);
  }
  refresh(id);
  return result;
}

export async function disposeCase(id: string, state: CaseState, reason: string): Promise<ActionResult> {
  return mutate(id, () => postDisposition(id, state, reason));
}

export async function approveReferral(id: string, reason: string): Promise<ActionResult> {
  return mutate(id, () => postReferral(id, reason));
}

export async function addNote(id: string, text: string): Promise<ActionResult> {
  return mutate(id, () => postNote(id, text));
}

export async function reassignCase(id: string, assignee: string): Promise<ActionResult> {
  return mutate(id, () => postAssignment(id, assignee));
}

export async function addReviewNote(id: string, body: string): Promise<ActionResult> {
  return mutate(id, () => postReviewNote(id, body));
}

export async function resolveReviewNote(id: string, noteId: number, resolution: string): Promise<ActionResult> {
  return mutate(id, () => postResolution(id, noteId, resolution));
}

/** Record the caller's independence statement for the case (one per user per case). */
export async function recordIndependence(id: string, statement: string, partiesChecked: string[]): Promise<ActionResult> {
  return mutate(id, () => postIndependence(id, statement, partiesChecked));
}

export type VerifyResult = { ok: true } | Failure;

/** Record the caller's verdict on one dossier claim. */
export async function verifyClaim(id: string, claimId: string, verdict: Verdict, note: string): Promise<VerifyResult> {
  let result: VerifyResult;
  try {
    await postVerification(id, claimId, verdict, note);
    result = { ok: true };
  } catch (e) {
    result = failure(e);
  }
  refresh(id); // verifying changes who may approve the referral
  return result;
}

export type WorkpaperResult = { ok: true; view: WorkpaperView } | Failure;

/** Save a new version of the auditor's workpaper. */
export async function saveWorkpaper(id: string, bodyMd: string): Promise<WorkpaperResult> {
  try {
    return { ok: true, view: await postWorkpaper(id, bodyMd) };
  } catch (e) {
    return failure(e);
  }
}

export type DossierRequestResult = { ok: boolean; status: number; message: string };

/** Ask for a dossier run. The API enforces access, the in-progress guard and the daily cap. */
export async function requestDossier(id: string): Promise<DossierRequestResult> {
  try {
    await postDossierRun(id);
    return { ok: true, status: 202, message: "Dossier requested." };
  } catch (e) {
    return e instanceof ApiError
      ? { ok: false, status: e.status, message: e.detail ?? "The dossier could not be requested." }
      : { ok: false, status: 0, message: "The dossier could not be requested." };
  }
}
