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
    const subscriptions = [
      {
        topic: `project:${projectId}:lifecycle`,
        event: "lifecycle_changed",
      },
      {
        topic: `project:${projectId}:dataset-status`,
        event: "dataset_status_changed",
      },
    ] as const
    let channels: ReturnType<typeof supabase.channel>[] = []
    let cancelled = false
    let subscribedCount = 0
    let initialRefreshSent = false

    async function connect() {
      await supabase.realtime.setAuth()
      if (cancelled) return
      channels = subscriptions.map(({ topic, event }) =>
        supabase
          .channel(topic, { config: { private: true } })
          .on("broadcast", { event }, () => void refresh())
          .subscribe((status) => {
            if (
              status === "SUBSCRIBED" &&
              ++subscribedCount === subscriptions.length &&
              !initialRefreshSent
            ) {
              initialRefreshSent = true
              void refresh()
            }
          })
      )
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
      for (const channel of channels) void supabase.removeChannel(channel)
    }
  }, [active, projectId, refresh])
}
