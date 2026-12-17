// Is the demo on here, and where is its Chat Page? (Stories 8.2, 8.3)
// One frontend image serves every site (demo, AWS), so the login page and the landing page
// ask the backend at run time. Until it answers, and on any error, the demo counts as off:
// a demo control that cannot work is never shown (Don Norman: constraints).
import { useEffect, useState } from "react";
import { api } from "@/api/client";

export type DemoStatus = { enabled: boolean; chatSlug: string | null };

const OFF: DemoStatus = { enabled: false, chatSlug: null };

export function useDemoStatus(): DemoStatus {
  const [status, setStatus] = useState<DemoStatus>(OFF);

  useEffect(() => {
    async function ask() {
      try {
        const { data } = await api.GET("/api/v1/demo");
        setStatus(data ? { enabled: data.enabled === true, chatSlug: data.chat_slug ?? null } : OFF);
      } catch {
        setStatus(OFF); // network down: the demo counts as off
      }
    }
    void ask();
  }, []);

  return status;
}
