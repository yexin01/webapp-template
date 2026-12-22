import type { Schemas } from "@/lib/api/client";

/** Why an endpoint is off, or that it is on. */
export function endpointState(endpoint: Schemas["WebhookEndpoint"]): string {
  if (endpoint.enabled) return "On";
  const since = endpoint.disabled_at
    ? `Off since ${new Date(endpoint.disabled_at).toLocaleDateString()}: `
    : "Off: ";
  switch (endpoint.disabled_reason) {
    case "gone":
      return `${since}the address answered 410 Gone.`;
    case "failing":
      return `${since}deliveries kept failing.`;
    default:
      return "Turned off here.";
  }
}

export function deliveryStatus(delivery: Schemas["WebhookDelivery"]): string {
  switch (delivery.status) {
    case "delivered":
      return "Delivered";
    case "failed":
      return "Failed";
    case "mocked":
      return "Not sent (mock mode)";
    case "pending":
      return delivery.failure ? "Will be tried again" : "Waiting to be sent";
  }
}

/** What the last attempt met, in a sentence; empty when there is nothing to add to the status. */
export function deliveryDetail(delivery: Schemas["WebhookDelivery"]): string {
  const answered = delivery.response_status === null ? "" : ` ${delivery.response_status}`;
  switch (delivery.failure) {
    case "timeout":
      return "No answer within 10 seconds.";
    case "unreachable":
      return "The address could not be reached.";
    case "certificate":
      return "Its certificate was not accepted.";
    case "redirect":
      return `It answered${answered} with a redirect, which is not followed.`;
    case "status":
      return `It answered${answered}.`;
    case "gone":
      return "It answered 410 Gone.";
    case "endpoint_off":
      return "The endpoint was off.";
    case "sending_off":
      return "Sending was turned off.";
    case "paused":
      return delivery.status === "failed"
        ? "The endpoint did not answer in time, or takes long to answer, and no attempt is left."
        : "The endpoint did not answer in time, or takes long to answer. It is tried again later.";
    case null:
      return answered ? `It answered${answered}.` : "";
  }
}
