import { LuDatabase, LuHardDrive, LuMail } from "react-icons/lu"

export type ProviderKind = "googledrive" | "gmail" | "postgres"

export function ProviderIcon({
  provider,
  size = 18,
}: {
  provider: ProviderKind
  size?: number
}) {
  const Icon =
    provider === "postgres"
      ? LuDatabase
      : provider === "gmail"
        ? LuMail
        : LuHardDrive

  return (
    <span className="inline-flex size-5 shrink-0 items-center justify-center text-primary">
      <Icon aria-hidden="true" size={size} strokeWidth={1.8} />
    </span>
  )
}
