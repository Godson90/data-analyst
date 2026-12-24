"use server";

import { cookies } from "next/headers";
import { revalidatePath } from "next/cache";
import { DEV_USER_COOKIE, devTokens } from "@/lib/session";

/** Dev only: remember which dev user the server should act as. A no-op outside dev. */
export async function switchDevUser(userId: string): Promise<void> {
  const tokens = devTokens(); // null unless APP_ENV === "dev" and DEV_TOKENS is set
  if (!tokens || !Object.hasOwn(tokens, userId)) return;
  (await cookies()).set(DEV_USER_COOKIE, userId, { httpOnly: true, sameSite: "lax", path: "/" });
  revalidatePath("/", "layout");
}
