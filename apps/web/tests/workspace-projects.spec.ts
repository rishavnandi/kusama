import { expect, test } from "@playwright/test"

test("provisions first-run context and enforces free account limits", async ({
  page,
}) => {
  test.skip(!process.env.KUSAMA_LIVE_E2E, "Requires local API and Supabase")

  const email = `projects-${Date.now()}@kusama.local`
  const password = "kusama-test-password"

  await page.goto("/signup")
  await page.getByLabel("EMAIL").fill(email)
  await page.getByLabel("PASSWORD").fill(password)
  await page.getByRole("button", { name: "Create account" }).click()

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
