import { expect, test } from "@playwright/test"

test("provisions first-run context and persists project switching", async ({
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
  await page.getByLabel("New project name").fill("QA project")
  await page.getByRole("button", { name: "Create", exact: true }).click()
  await expect(page.getByRole("heading", { name: "QA project" })).toBeVisible()

  await page
    .getByLabel("Active project")
    .selectOption({ label: "Personal project" })
  await expect(
    page.getByRole("heading", { name: "Personal project" })
  ).toBeVisible()

  await page.getByLabel("Active project").selectOption({ label: "QA project" })
  await expect(page.getByRole("heading", { name: "QA project" })).toBeVisible()
  await page.reload()
  await expect(page.getByRole("heading", { name: "QA project" })).toBeVisible()

  await page.getByRole("button", { name: "Sign out" }).click()
  await expect(page).toHaveURL(/\/login$/)
  await page.getByLabel("EMAIL").fill(email)
  await page.getByLabel("PASSWORD").fill(password)
  await page.getByRole("button", { name: "Sign in" }).click()
  await expect(page).toHaveURL(/\/overview$/)
  await expect(page.getByRole("heading", { name: "QA project" })).toBeVisible()

  await page.getByRole("button", { name: "Manage projects" }).click()
  await page.getByLabel("New workspace name").fill("Archived workspace")
  await page.getByLabel("First project name").fill("Only project")
  await page.getByRole("button", { name: "Create workspace" }).click()
  await expect(
    page.getByRole("heading", { name: "Only project" })
  ).toBeVisible()

  page.once("dialog", (dialog) => dialog.accept())
  await page.getByRole("button", { name: "Manage projects" }).click()
  await page.getByRole("button", { name: "Archive active project" }).click()
  await expect(
    page.getByLabel("Active project", { exact: true })
  ).not.toContainText("Only project")

  await page.getByRole("button", { name: "Manage projects" }).click()
  await page
    .getByLabel("Project workspace")
    .selectOption({ label: "Archived workspace" })
  await page.getByLabel("New project name").fill("Replacement project")
  await page.getByRole("button", { name: "Create", exact: true }).click()
  await expect(
    page.getByRole("heading", { name: "Replacement project" })
  ).toBeVisible()
})
