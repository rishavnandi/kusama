import { SiGmail, SiGoogledrive, SiPostgresql } from "react-icons/si"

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
      ? SiPostgresql
      : provider === "gmail"
        ? SiGmail
        : SiGoogledrive

  return <Icon aria-hidden="true" className="text-primary" size={size} />
}
