import { NextRequest, NextResponse } from "next/server";
import { getAuthSecret, verifyHs256Jwt } from "@/lib/oauth";

export async function GET(req: NextRequest) {
  const githubConfigured = Boolean(process.env.GITHUB_CLIENT_ID?.trim());
  const token = req.cookies.get("ce_session")?.value || "";
  const secret = getAuthSecret();
  const payload = verifyHs256Jwt(token, secret);

  if (!payload) {
    return NextResponse.json({
      authenticated: false,
      github_configured: githubConfigured,
    });
  }

  return NextResponse.json({
    authenticated: true,
    token,
    username: String(payload.username || "github_user"),
    github_configured: githubConfigured,
  });
}
