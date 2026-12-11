import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { apiClient, ApiError, classifyFailure } from "./client";

/**
 * Builds a minimal Response-like object matching the fields client.ts reads:
 * res.ok, res.status, res.statusText, res.text(), res.json().
 */
function mockResponse(status: number, body: unknown): Response {
  const text = typeof body === "string" ? body : JSON.stringify(body);
  return {
    ok: status >= 200 && status < 300,
    status,
    statusText: `HTTP ${status}`,
    text: async () => text,
    json: async () => (typeof body === "string" ? JSON.parse(text) : body),
  } as unknown as Response;
}

describe("classifyFailure", () => {
  it("classifies 401 as auth", () => {
    expect(classifyFailure(new ApiError("no", 401))).toBe("auth");
  });
  it("classifies 403 as auth", () => {
    expect(classifyFailure(new ApiError("no", 403))).toBe("auth");
  });
  it("classifies other 4xx as client", () => {
    expect(classifyFailure(new ApiError("bad", 422))).toBe("client");
  });
  it("classifies 5xx as server", () => {
    expect(classifyFailure(new ApiError("boom", 500))).toBe("server");
    expect(classifyFailure(new ApiError("boom", 503))).toBe("server");
  });
  it("classifies a non-HTTP error (fetch TypeError) as network", () => {
    expect(classifyFailure(new TypeError("Failed to fetch"))).toBe("network");
    expect(classifyFailure(new Error("whatever"))).toBe("network");
  });
});

describe("apiClient error handling preserves HTTP status", () => {
  const fetchMock = vi.fn();

  beforeEach(() => {
    vi.stubGlobal("fetch", fetchMock);
    fetchMock.mockReset();
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("HTTP 200: returns parsed body (API Online path)", async () => {
    fetchMock.mockResolvedValueOnce(mockResponse(200, { status: "ok" }));
    await expect(apiClient.getHealth()).resolves.toEqual({ status: "ok" });
  });

  it("HTTP 401: throws ApiError with status 401 -> auth (not offline)", async () => {
    fetchMock.mockResolvedValueOnce(mockResponse(401, { detail: "Not authenticated" }));
    const err = await apiClient.listCases().then(
      () => null,
      (e) => e,
    );
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).status).toBe(401);
    expect(classifyFailure(err)).toBe("auth");
  });

  it("HTTP 403: preserves the backend write-authorization detail message -> auth", async () => {
    const detail = "Write access requires an authorized ANALYST or REVIEWER session.";
    fetchMock.mockResolvedValueOnce(mockResponse(403, { detail }));
    const err = await apiClient.ensureSyntheticDemo().then(
      () => null,
      (e) => e,
    );
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).status).toBe(403);
    // Meaningful message is preserved, not swallowed.
    expect((err as ApiError).message).toBe(detail);
    // Classified as authorization -> App routes to an action notice, NOT the health indicator.
    expect(classifyFailure(err)).toBe("auth");
  });

  it("HTTP 500: throws ApiError with status 500 -> server (degraded, not offline)", async () => {
    fetchMock.mockResolvedValueOnce(mockResponse(500, { detail: "Internal Server Error" }));
    const err = await apiClient.getHealth().then(
      () => null,
      (e) => e,
    );
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).status).toBe(500);
    expect(classifyFailure(err)).toBe("server");
  });

  it("Network failure: fetch rejects -> non-ApiError -> network (offline)", async () => {
    fetchMock.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    const err = await apiClient.getHealth().then(
      () => null,
      (e) => e,
    );
    expect(err).not.toBeInstanceOf(ApiError);
    expect(classifyFailure(err)).toBe("network");
  });

  it("Non-JSON error body: still throws ApiError with HTTP status fallback message", async () => {
    fetchMock.mockResolvedValueOnce(mockResponse(502, "upstream gateway error"));
    const err = await apiClient.listCases().then(
      () => null,
      (e) => e,
    );
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).status).toBe(502);
    expect((err as ApiError).message).toContain("502");
    expect(classifyFailure(err)).toBe("server");
  });
});
