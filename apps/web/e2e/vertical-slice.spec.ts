import { expect, test } from "@playwright/test";

test("authenticates and reconstructs real OTLP telemetry", async ({ page }) => {
  await page.goto("/");
  await page.getByLabel("Email").fill(process.env.RUNSENTRY_ADMIN_EMAIL ?? "admin@localhost");
  await page
    .getByLabel("Password")
    .fill(process.env.RUNSENTRY_ADMIN_PASSWORD ?? "replace-with-at-least-12-characters");
  const loginResponse = page.waitForResponse((response) => response.url().includes("/api/v1/auth/login"));
  await page.getByRole("button", { name: "Open RunSentry" }).click();
  const login = await (await loginResponse).json();

  await expect(page.getByRole("heading", { name: "Agent overview" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Recent traces" })).toBeVisible();

  const projectsResponse = await page.request.get("/api/v1/projects");
  expect(projectsResponse.ok()).toBeTruthy();
  const projects = await projectsResponse.json();
  const evalResponse = await page.request.post(`/api/v1/projects/${projects[0].id}/eval-runs`, {
    headers: { "X-CSRF-Token": login.csrf_token },
    data: {
      trace_id: "latest",
      case: {
        id: "playwright-latency-gate",
        input: { source: "real-compose-stack" },
        expected_behavior: { maximum_latency_ms: 120000 },
        provenance: { source: "playwright", review_status: "approved" },
      },
      evaluators: [
        {
          name: "maximum_latency",
          parameters: { maximum_latency_ms: 120000 },
          required: true,
        },
      ],
    },
  });
  expect(evalResponse.ok()).toBeTruthy();
  const evalRun = await evalResponse.json();
  await expect
    .poll(async () => {
      const response = await page.request.get(
        `/api/v1/projects/${projects[0].id}/eval-runs/${evalRun.id}`,
      );
      return (await response.json()).status;
    })
    .toBe("succeeded");

  const firstTrace = page.locator("tbody tr").first();
  await expect(firstTrace).toBeVisible({ timeout: 30_000 });
  await firstTrace.click();

  await expect(page.getByText("Trace timeline")).toBeVisible();
  await expect(page.locator(".tree-row").first()).toBeVisible();
  await expect(page.getByText("Schema provenance")).toBeVisible();
  await expect(page.getByText(/canonical_schema_version/)).toBeVisible();
  await expect(page.getByText("Native evaluations")).toBeVisible();
  await expect(page.getByText("maximum latency")).toBeVisible();
});
