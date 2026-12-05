import crypto from "crypto";
import { NextResponse } from "next/server";
import { getRequestOrigin } from "@/lib/oauth";

export async function GET(req: Request) {
  const clientId = process.env.GITHUB_CLIENT_ID?.trim() || "";
  if (!clientId) {
    return NextResponse.json(
      { error: "GITHUB_CLIENT_ID is not configured" },
      { status: 503 }
    );
  }

  const state = crypto.randomBytes(16).toString("hex");
  const origin = getRequestOrigin(req);
  const redirectUri = `${origin}/api/auth/callback/github`;

  const authUrl = new URL("https://github.com/login/oauth/authorize");
  authUrl.searchParams.set("client_id", clientId);
  authUrl.searchParams.set("redirect_uri", redirectUri);
  authUrl.searchParams.set("scope", "read:user");
  authUrl.searchParams.set("state", state);

  const res = NextResponse.redirect(authUrl.toString());
  res.cookies.set("oauth_state", state, {
    httpOnly: true,
    sameSite: "lax",
    path: "/",
    maxAge: 600,
    secure: process.env.NODE_ENV === "production",
  });
  return res;
}
