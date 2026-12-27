import "server-only";
import { getServerConfig } from "@/lib/server/config";
import { CloudflareD1Store } from "@/lib/storage/d1-rest";
import { LocalNdjsonStore } from "@/lib/storage/local-ndjson";
import { SupabaseRestStore } from "@/lib/storage/supabase-rest";
import type { BlindListenStore } from "@/lib/storage/types";

export function createStoreFromConfig(): BlindListenStore {
  const cfg = getServerConfig();

  if (cfg.storageMode === "supabase") {
    if (!cfg.supabaseUrl || !cfg.supabaseServiceRoleKey) {
      throw new Error(
        "BLIND_LISTEN_STORAGE_MODE=supabase requires SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY.",
      );
    }
    return new SupabaseRestStore(cfg.supabaseUrl, cfg.supabaseServiceRoleKey);
  }

  if (cfg.storageMode === "d1") {
    if (!cfg.cfAccountId || !cfg.cfD1DatabaseId || !cfg.cfApiToken) {
      throw new Error(
        "BLIND_LISTEN_STORAGE_MODE=d1 requires CLOUDFLARE_ACCOUNT_ID, CLOUDFLARE_D1_DATABASE_ID, and CLOUDFLARE_API_TOKEN.",
      );
    }
    return new CloudflareD1Store(
      cfg.cfAccountId,
      cfg.cfD1DatabaseId,
      cfg.cfApiToken,
    );
  }

  return new LocalNdjsonStore(cfg.dataDir);
}
