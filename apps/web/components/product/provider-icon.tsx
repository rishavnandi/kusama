import { MatrixGlyph } from "@/components/ui/matrix-glyph"

export type ProviderKind = "googledrive" | "gmail" | "postgres"

export function ProviderIcon({
  provider,
  size = 18,
}: {
  provider: ProviderKind
  size?: number
}) {
  if (provider === "postgres") {
    return <MatrixGlyph name="database" size={size} className="text-primary" />
  }

  if (provider === "gmail") {
    return (
      <svg
        aria-hidden="true"
        className="text-primary"
        fill="none"
        height={size}
        viewBox="0 0 24 24"
        width={size}
      >
        <path
          d="M3.5 5.5 12 12l8.5-6.5M4 18.5V6.2a1.7 1.7 0 0 1 2.7-1.36L12 8.93l5.3-4.09A1.7 1.7 0 0 1 20 6.2v12.3"
          stroke="currentColor"
          strokeLinecap="square"
          strokeLinejoin="miter"
          strokeWidth="1.7"
        />
      </svg>
    )
  }

  return (
    <svg
      aria-hidden="true"
      className="text-primary"
      fill="currentColor"
      height={size}
      viewBox="0 0 24 24"
      width={size}
    >
      <path d="M8.1 3h4.8l8.1 14H16.2L8.1 3Z" opacity=".85" />
      <path d="M8.1 3 3 12h5.5l4.4-7.6L12.9 3H8.1Z" opacity=".55" />
      <path d="M3 12h13.2l2.8 5H5.8L3 12Z" />
    </svg>
  )
}
