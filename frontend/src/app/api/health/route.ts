// Liveness/readiness for Kubernetes and the load balancer: the Next.js server is up.
// Deliberately does not call the backend, so a backend outage does not take the UI out
// of rotation (pages render their own error states).
export function GET(): Response {
  return Response.json({ status: "ok" }, { headers: { "Cache-Control": "no-store" } });
}
