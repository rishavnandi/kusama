export function safeRedirectPath(
  value: string | string[] | null | undefined,
  fallback = "/overview"
) {
  const path = typeof value === "string" ? value : fallback
  return path.startsWith("/") &&
    !path.startsWith("//") &&
    !path.includes("\\")
    ? path
    : fallback
}
