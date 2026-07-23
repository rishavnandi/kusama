"use client"

import { useEffect } from "react"

import { createClient } from "@/lib/supabase/client"

export function useProjectLifecycle(
  projectId: string,
  refresh: () => void | Promise<void>,
  active = true
) {
  useEffect(() => {
    if (!active) return
    const supabase = createClient()
    const topic = `project:${projectId}:lifecycle`
    let channel: ReturnType<typeof supabase.channel> | undefined
    let cancelled = false

    async function connect() {
      await supabase.realtime.setAuth()
      if (cancelled) return
      channel = supabase
        .channel(topic, { config: { private: true } })
        .on("broadcast", { event: "lifecycle_changed" }, () => void refresh())
        .subscribe((status) => {
          if (status === "SUBSCRIBED") void refresh()
        })
    }

    const refreshWhenVisible = () => {
      if (document.visibilityState === "visible") void refresh()
    }
    void connect().catch(() => undefined)
    document.addEventListener("visibilitychange", refreshWhenVisible)
    window.addEventListener("online", refreshWhenVisible)
    return () => {
      cancelled = true
      document.removeEventListener("visibilitychange", refreshWhenVisible)
      window.removeEventListener("online", refreshWhenVisible)
      if (channel) void supabase.removeChannel(channel)
    }
  }, [active, projectId, refresh])
}
