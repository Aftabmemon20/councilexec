import crypto from "crypto";
import { NextRequest, NextResponse } from "next/server";
import { getAuthSecret, getRequestOrigin, signHs256Jwt } from "@/lib/oauth";

export async function GET(req: NextRequest) {
  const origin = getRequestOrigin(req);
  const code = req.nextUrl.searchParams.get("code") || "";
  const state = req.nextUrl.searchParams.get("state") || "";
  const savedState = req.cookies.get("oauth_state")?.value || "";

  const clearState = (res: NextResponse) => {
    res.cookies.set("oauth_state", "", {
      httpOnly: true,
      sameSite: "lax",
      path: "/",
      maxAge: 0,
      secure: process.env.NODE_ENV === "production",
    });
    return res;
  };

  if (!code || !state || !savedState) {
    return clearState(NextResponse.redirect(`${origin}/?auth_error=oauth_state`));
  }

  const stateBuf = Buffer.from(state, "utf8");
  const savedBuf = Buffer.from(savedState, "utf8");
  if (
    stateBuf.length !== savedBuf.length ||
    !crypto.timingSafeEqual(stateBuf, savedBuf)
  ) {
    return clearState(NextResponse.redirect(`${origin}/?auth_error=oauth_state`));
  }

  const clientId = process.env.GITHUB_CLIENT_ID?.trim() || "";
  const clientSecret = process.env.GITHUB_CLIENT_SECRET?.trim() || "";
  const authSecret = getAuthSecret();
  if (!clientId || !clientSecret || !authSecret) {
    return clearState(NextResponse.redirect(`${origin}/?auth_error=oauth_config`));
  }

  try {
    const tokenRes = await fetch("https://github.com/login/oauth/access_token", {
      method: "POST",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        client_id: clientId,
        client_secret: clientSecret,
        code,
        redirect_uri: `${origin}/api/auth/callback/github`,
      }),
    });

    if (!tokenRes.ok) {
      return clearState(
        NextResponse.redirect(`${origin}/?auth_error=token_exchange`)
      );
    }

    const tokenData = (await tokenRes.json()) as { access_token?: string };
    if (!tokenData.access_token) {
      return clearState(
        NextResponse.redirect(`${origin}/?auth_error=token_missing`)
      );
    }

    const userRes = await fetch("https://api.github.com/user", {
      headers: {
        Authorization: `Bearer ${tokenData.access_token}`,
        Accept: "application/vnd.github+json",
        "User-Agent": "CouncilExec",
      },
    });

    if (!userRes.ok) {
      return clearState(
        NextResponse.redirect(`${origin}/?auth_error=user_fetch`)
      );
    }

    const ghUser = (await userRes.json()) as {
      id?: number | string;
      login?: string;
      email?: string | null;
    };
    if (!ghUser.id || !ghUser.login) {
      return clearState(
        NextResponse.redirect(`${origin}/?auth_error=user_profile`)
      );
    }

    const nowSec = Math.floor(Date.now() / 1000);
    const jwtToken = signHs256Jwt(
      {
        sub: String(ghUser.id),
        github_id: String(ghUser.id),
        username: ghUser.login,
        email: ghUser.email ?? null,
        iat: nowSec,
        exp: nowSec + 3600,
      },
      authSecret
    );

    const res = NextResponse.redirect(`${origin}/`);
    res.cookies.set("ce_session", jwtToken, {
      httpOnly: true,
      sameSite: "lax",
      path: "/",
      maxAge: 3600,
      secure: process.env.NODE_ENV === "production",
    });
    return clearState(res);
  } catch {
    return clearState(NextResponse.redirect(`${origin}/?auth_error=oauth_failed`));
  }
}
