import { handleBlindAudioStream } from "@/lib/server/audio-stream";

export const dynamic = "force-dynamic";

export async function GET(
  request: Request,
  context: { params: Promise<{ itemId: string }> },
) {
  const { itemId } = await context.params;
  return handleBlindAudioStream(request, itemId);
}
