import { expect, test } from "@playwright/test"

test("landing routes unauthenticated users to sign in", async ({ page }) => {
  const consoleErrors: string[] = []
  page.on("console", (message) => {
    if (message.type() === "error") consoleErrors.push(message.text())
  })

  await page.goto("/")
  await expect(page).toHaveTitle(/Kusama/)
  await expect(
    page.getByRole("heading", {
      name: "Build models with an agent you can audit.",
    })
  ).toBeVisible()

  await page.getByRole("link", { name: "OPEN STUDIO" }).first().click()
  await expect(page).toHaveURL(/\/login$/)
  await expect(
    page.getByRole("heading", { name: "Sign in to your workspace" })
  ).toBeVisible()
  expect(consoleErrors).toEqual([])
})

test("Google-only signup is available", async ({ page }) => {
  await page.goto("/signup")
  await expect(
    page.getByRole("heading", { name: "Create your workspace" })
  ).toBeVisible()
  await expect(
    page.getByRole("button", { name: "Continue with Google" })
  ).toBeVisible()
  await expect(page.locator('input[type="password"]')).toHaveCount(0)
})

test("pricing plans and billing terms are available", async ({ page }) => {
  await page.goto("/pricing")
  await expect(
    page.getByRole("heading", { name: "Plans that scale with the work." })
  ).toBeVisible()
  await expect(
    page.getByRole("heading", { name: "STARTER", exact: true })
  ).toBeVisible()
  await expect(
    page.getByRole("heading", { name: "PRO", exact: true })
  ).toBeVisible()
  await expect(
    page.getByRole("heading", { name: "SCALE", exact: true })
  ).toBeVisible()
  await expect(page.getByText("$20", { exact: true })).toBeVisible()
  await expect(page.getByText("5 workspaces", { exact: true })).toBeVisible()
  await expect(
    page.getByText("5 active projects", { exact: true })
  ).toBeVisible()
  await expect(
    page.getByRole("heading", { name: "See exactly what compute costs." })
  ).toBeVisible()
  await expect(
    page
      .locator("p:visible, th:visible")
      .filter({ hasText: /^PER HOUR$/ })
      .first()
  ).toBeVisible()
  await expect(
    page
      .locator("p:visible, th:visible")
      .filter({ hasText: /^PER SECOND$/ })
      .first()
  ).toBeVisible()
  await expect(
    page.locator("p:visible, td:visible").filter({ hasText: /^\$7\.45416$/ })
  ).toBeVisible()
  await expect(
    page.locator("p:visible, td:visible").filter({ hasText: /^\$0\.0020706$/ })
  ).toBeVisible()
  await expect(
    page.getByText("SECURE CHECKOUT · MANAGE OR CANCEL ANYTIME")
  ).toBeVisible()
})
