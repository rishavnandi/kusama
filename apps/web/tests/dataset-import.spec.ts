import { expect, test } from "@playwright/test"

test("imports, inspects, queries, and chats with a real dataset", async ({
  page,
}) => {
  test.skip(
    !process.env.KUSAMA_LIVE_E2E,
    "Requires local API, Supabase, and Inngest"
  )

  await page.goto("/signup")
  await page.getByLabel("EMAIL").fill(`qa-${Date.now()}@kusama.local`)
  await page.getByLabel("PASSWORD").fill("kusama-test-password")
  await page.getByRole("button", { name: "Create account" }).click()
  await expect(page).toHaveURL(/\/overview$/)
  await page.getByRole("link", { name: "Import dataset" }).first().click()
  await expect(page).toHaveURL(/\/datasets\/new$/)
  await page.getByPlaceholder("Defaults to the file name").fill("QA customers")
  await page.locator('input[type="file"]').setInputFiles({
    name: "customers.csv",
    mimeType: "text/csv",
    buffer: Buffer.from(
      "customer_id,segment,monthly_charges\nc_1,small,42.5\nc_2,enterprise,79\nc_3,enterprise,\n"
    ),
  })
  await page.getByRole("button", { name: "Import dataset" }).click()

  await expect(page).toHaveURL(/\/datasets\/[0-9a-f-]{36}$/)
  const datasetUrl = page.url()
  await expect(
    page.getByRole("heading", { name: "QA customers" })
  ).toBeVisible()
  await expect(page.getByRole("cell", { name: "c_1" })).toBeVisible({
    timeout: 30_000,
  })

  await page.getByRole("link", { name: "Kusama home" }).click()
  await expect(page).toHaveURL(/\/overview$/)
  await expect(
    page.locator("#datasets").getByText("QA customers", { exact: true })
  ).toBeVisible()
  await expect(
    page.locator("#datasets").getByText("ready", { exact: true })
  ).toBeVisible()
  await page.goto(datasetUrl)

  await page.reload()
  await expect(
    page.getByRole("heading", { name: "QA customers" })
  ).toBeVisible()

  await page.getByRole("tab", { name: "Health" }).click()
  await expect(page.getByText("COMPLETENESS", { exact: true })).toBeVisible()
  await page.getByRole("tab", { name: "History" }).click()
  await expect(page.getByText("Version 1", { exact: true })).toBeVisible()

  await page.getByRole("tab", { name: "Schema" }).click()
  await expect(
    page.getByRole("cell", { name: "monthly_charges" })
  ).toBeVisible()

  await page
    .getByLabel("SQL query")
    .fill(
      "SELECT segment, count(*) AS customers FROM dataset GROUP BY segment ORDER BY customers DESC"
    )
  await page.getByRole("button", { name: "Run query" }).click()
  await expect(page.getByRole("cell", { name: "enterprise" })).toBeVisible()
  await expect(
    page.locator("section").last().getByRole("cell", { name: "2", exact: true })
  ).toBeVisible()

  await page.getByRole("link", { name: "Ask agent" }).click()
  await expect(page).toHaveURL(/\/analysis\/[0-9a-f-]{36}$/)
  const prompt = "Summarize this dataset in one short sentence."
  await page.getByLabel("Ask about this dataset").fill(prompt)
  await page.getByRole("button", { name: "Send message" }).click()
  const answer = page
    .locator("article")
    .filter({ hasText: "KUSAMA AGENT" })
    .last()
  await expect(answer.locator(".agent-markdown")).toBeVisible({
    timeout: 60_000,
  })
  const answerText = await answer.locator(".agent-markdown").innerText()
  expect(answerText.trim().length).toBeGreaterThan(0)

  await page.reload()
  await expect(page.getByText(prompt, { exact: true })).toBeVisible()
  await expect(page.locator(".agent-markdown").last()).toContainText(answerText)

  await page.getByRole("button", { name: "Sign out" }).click()
  await page.getByRole("link", { name: "Create an account" }).click()
  await expect(page).toHaveURL(/\/signup$/)
  await page.getByLabel("EMAIL").fill(`qa-other-${Date.now()}@kusama.local`)
  await page.getByLabel("PASSWORD").fill("kusama-test-password")
  await page.getByRole("button", { name: "Create account" }).click()
  await expect(page).toHaveURL(/\/overview$/)

  const response = await page.goto(datasetUrl)
  expect(response?.status()).toBe(404)
})
