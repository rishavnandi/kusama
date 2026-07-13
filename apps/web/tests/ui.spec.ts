import { expect, test } from "@playwright/test"

test("landing and product mock interactions", async ({ page, isMobile }) => {
  test.skip(Boolean(isMobile), "Desktop workflow")
  const consoleErrors: string[] = []
  page.on("console", (message) => {
    if (message.type() === "error") consoleErrors.push(message.text())
  })

  await page.goto("/")
  await expect(page).toHaveTitle(/Kusama/)
  await expect(
    page.getByRole("heading", { name: "From raw data to a deployed model." })
  ).toBeVisible()

  await page.getByRole("link", { name: "Explore the interface" }).click()
  await expect(page).toHaveURL(/datasets\/customer-churn/)
  await page
    .getByRole("textbox", { name: "Filter dataset columns" })
    .fill("churn_score")
  await expect(page.locator("tbody tr")).toHaveCount(1)
  await expect(page.getByRole("cell", { name: "churn_score" })).toBeVisible()

  await page.goto("/analysis/churn-drivers")
  await page.getByRole("button", { name: "Pause plan" }).click()
  await expect(page.getByText("PAUSED", { exact: true })).toBeVisible()
  await expect(page.getByRole("button", { name: "Run plan" })).toBeVisible()
  expect(consoleErrors).toEqual([])
})

test("mobile dataset navigation remains usable", async ({ page, isMobile }) => {
  test.skip(!isMobile, "Mobile workflow")
  await page.goto("/datasets/customer-churn")
  await expect(
    page.getByRole("heading", { name: "customer_churn_v3" })
  ).toBeVisible()
  await page.getByRole("button", { name: "Open navigation" }).click()
  await expect(page.getByRole("heading", { name: "KUSAMA" })).toBeVisible()
  await expect(
    page.getByRole("navigation", { name: "Studio navigation" })
  ).toBeVisible()
})
