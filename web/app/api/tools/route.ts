import { tools } from "../../../lib/server/routes";
export const runtime = "nodejs";
export const dynamic = "force-dynamic";
// A poll can contain up to three filing syncs. Self-hosted execution is bounded.
export const maxDuration = 600;
export const POST = (req: Request) => tools(req);
