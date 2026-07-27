import { expect, test } from "@playwright/test"

const limitStorageState = process.env.KUSAMA_LIMIT_E2E_STORAGE_STATE
test.use({ storageState: limitStorageState })

test("enforces free account limits for a seeded account", async ({
  page,
}) => {
  test.skip(!process.env.KUSAMA_LIVE_E2E, "Requires local API and Supabase")
  test.skip(
    !limitStorageState,
    "Requires a seeded account at the free workspace and project limits"
  )

  await page.goto("/overview")
  await expect(page).toHaveURL(/\/overview$/)
  await expect(
    page.getByRole("heading", { name: "Personal project" })
  ).toBeVisible()
  await expect(page.getByLabel("Active project")).toHaveValue(/.+/)

  await page.getByRole("button", { name: "Manage projects" }).click()
  await expect(
    page.getByText("Your account has reached its active-project limit.")
  ).toBeVisible()
  await expect(
    page.getByText("Your account has reached its workspace limit.")
  ).toBeVisible()
  await expect(page.getByLabel("New project name")).toBeDisabled()
  await expect(page.getByLabel("New workspace name")).toBeDisabled()
})
