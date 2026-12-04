import * as React from "react"
import { cn } from "../../lib/utils"
import { useSocketStore } from "../../stores/socketStore"

// Status as a small square lamp: fresh when live, amber while reconnecting,
// hollow when off. Colour carries meaning only here.
const statusConfig = {
  connected: {
    lamp: "bg-fresh border-fresh",
    text: "Live updates connected",
  },
  reconnecting: {
    lamp: "bg-amber-400 border-amber-500",
    text: "Reconnecting…",
  },
  disconnected: {
    lamp: "bg-transparent border-muted-foreground",
    text: "Live updates off: refresh to see changes",
  },
}

export function ConnectionStatus({ status, className }) {
  const storeStatus = useSocketStore((state) => state.connectionStatus)
  const currentStatus = status || storeStatus || "disconnected"
  const config = statusConfig[currentStatus] || statusConfig.disconnected

  return (
    <div
      className={cn("group relative flex h-9 items-center justify-center px-2", className)}
      title={config.text}
      role="status"
      aria-label={config.text}
    >
      <span className={cn("block h-2 w-2 border", config.lamp, { "animate-pulse": currentStatus === "reconnecting" })} />

      <div className="pointer-events-none absolute right-0 top-full z-[60] mt-1 hidden w-max border border-foreground bg-popover px-2.5 py-1.5 shadow-label-sm group-hover:block">
        <div className="flex items-center gap-1.5 font-mono text-[10.5px] uppercase tracking-[0.08em] text-foreground">
          <span className={cn("inline-block h-1.5 w-1.5 border", config.lamp)} />
          {config.text}
        </div>
      </div>
    </div>
  )
}

export default ConnectionStatus
