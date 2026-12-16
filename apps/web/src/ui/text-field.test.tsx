import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";

import { ApiError, type FieldIssue, type FormErrors } from "@/lib/api/errors";

import { FormError, inputErrors, TextField } from "./text-field";

const ignore = () => undefined;

describe("TextField (FE-03, FE-09)", () => {
  it("labels its input, and passes on what an input takes", () => {
    render(<TextField label="Name" value="" onChange={ignore} maxLength={240} autoComplete="off" />);
    const input = screen.getByLabelText("Name");
    expect(input.tagName).toBe("INPUT");
    expect(input).toHaveAttribute("maxlength", "240");
    expect(input).toHaveAttribute("autocomplete", "off");
  });

  it("is neither invalid nor described while it has no error", () => {
    render(<TextField label="Name" value="" onChange={ignore} error={null} />);
    const input = screen.getByLabelText("Name");
    expect(input).not.toHaveAttribute("aria-invalid");
    expect(input).not.toHaveAttribute("aria-describedby");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("marks its input invalid, reads the error out when it appears, and makes it the input's description", () => {
    render(<TextField label="Name" value="x" onChange={ignore} error="Enter a name." />);
    const input = screen.getByLabelText("Name");
    expect(input).toHaveAttribute("aria-invalid", "true");
    expect(input).toHaveAccessibleDescription("Enter a name.");
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Enter a name.");
    expect(alert).toHaveClass("field-error");
  });

  it("gives each field ids of its own, so two fields' errors never cross", () => {
    render(
      <>
        <TextField label="First" value="" onChange={ignore} error="First is wrong." />
        <TextField label="Second" value="" onChange={ignore} error="Second is wrong." />
      </>,
    );
    expect(screen.getByLabelText("First")).toHaveAccessibleDescription("First is wrong.");
    expect(screen.getByLabelText("Second")).toHaveAccessibleDescription("Second is wrong.");
  });

  it("hands what is typed to onChange, and puts its children on the input's row", async () => {
    function Controlled() {
      const [value, setValue] = useState("");
      return (
        <TextField label="Name" value={value} onChange={setValue}>
          <button type="submit">Create</button>
        </TextField>
      );
    }
    render(<Controlled />);
    const input = screen.getByLabelText("Name");
    await userEvent.type(input, "Beta");
    expect(input).toHaveValue("Beta");
    expect(screen.getByRole("button", { name: "Create" }).parentElement).toBe(input.parentElement);
  });
});

describe("FormError", () => {
  it("reads the form's own message out, and renders nothing without one", () => {
    const { container, rerender } = render(<FormError message={null} />);
    expect(container).toBeEmptyDOMElement();
    rerender(<FormError message="Extra inputs are not permitted" />);
    expect(screen.getByRole("alert")).toHaveTextContent("Extra inputs are not permitted");
  });
});

describe("inputErrors: where a rejected submission's messages go (FE-03, FE-10)", () => {
  const issue = (location: string, field: string, message: string): FieldIssue => ({
    location,
    field,
    message,
    type: "value_error",
  });
  const invalid = "The request body or parameters are invalid.";
  /** A 422 as the API sends it: a generic message, and what was wrong with each field. */
  const rejected = (...issues: FieldIssue[]) =>
    new ApiError(422, "VALIDATION_FAILED", invalid, "req_1", { fieldErrors: issues });

  it("puts an issue for a field of the form next to that field", () => {
    const error = rejected(issue("body", "name", "String should have at most 120 characters"));
    expect(inputErrors(error, ["name"], "name")).toEqual({
      fields: { name: "String should have at most 120 characters" },
      form: null,
    });
  });

  it("puts an issue for any other field, or outside the body, in the form's own message", () => {
    const error = rejected(
      issue("body", "colour", "Extra inputs are not permitted"),
      issue("query", "limit", "Input should be a valid integer"),
    );
    expect(inputErrors(error, ["name"], "name")).toEqual({
      fields: {},
      form: "Extra inputs are not permitted. Input should be a valid integer.",
    });
  });

  it("puts each issue in its place when a submission has both kinds", () => {
    const error = rejected(
      issue("body", "name", "Too long."),
      issue("body", "", "The body is not an object."),
      issue("body", "name", "A second issue for the name."),
    );
    expect(inputErrors(error, ["name"], "name")).toEqual({
      fields: { name: "Too long." },
      form: "The body is not an object.",
    });
  });

  it.each([
    ["a conflict", new ApiError(409, "CONFLICT", "Name is already taken.", null)],
    [
      "the server's own check",
      new ApiError(400, "INVALID_REQUEST", "Name must not contain NUL characters.", null),
    ],
    [
      "a 422 with no issue listed",
      new ApiError(422, "VALIDATION_FAILED", "A project with this name exists.", null),
    ],
  ])(
    "puts an input error that lists no issue (%s) next to the main field, as the server worded it",
    (_case, error) => {
      expect(inputErrors(error, ["name", "description"], "name")).toEqual({
        fields: { name: error.message },
        form: null,
      });
    },
  );

  // An issue's message and a problem's detail can be any string, empty too. A message with no text would show
  // nothing, and the panel would not show the failure any other way: a submission must never fail in silence.
  it.each<[string, ApiError, FormErrors<"name">]>([
    [
      "an issue for the field",
      rejected(issue("body", "name", "")),
      { fields: { name: invalid }, form: null },
    ],
    [
      "an issue for the form, only spaces",
      rejected(issue("body", "colour", "  ")),
      { fields: {}, form: invalid },
    ],
    [
      "an issue among others",
      rejected(issue("body", "colour", ""), issue("query", "limit", "Input should be a valid integer")),
      { fields: {}, form: `${invalid} Input should be a valid integer.` },
    ],
    [
      "a conflict",
      new ApiError(409, "CONFLICT", "", null),
      { fields: { name: "Could not complete this" }, form: null },
    ],
    [
      "the server's own check",
      new ApiError(400, "INVALID_REQUEST", " ", null),
      { fields: { name: "Request not accepted" }, form: null },
    ],
    [
      "a 422 whose own message is empty too",
      new ApiError(422, "VALIDATION_FAILED", "", null, { fieldErrors: [issue("body", "name", "")] }),
      { fields: { name: "Check your input" }, form: null },
    ],
  ])(
    "places no message without text (%s): the failure's own message stands in, or its title",
    (_case, error, placed) => {
      expect(inputErrors(error, ["name"], "name")).toEqual(placed);
    },
  );

  it.each<[string, unknown]>([
    ["a network failure", ApiError.network()],
    ["a timeout", ApiError.timeout()],
    ["an expired session", new ApiError(401, "UNAUTHENTICATED", "Token expired.", null)],
    ["a refusal", new ApiError(403, "FORBIDDEN", "Only admins.", null)],
    ["a server error", new ApiError(500, "INTERNAL_ERROR", "Boom.", "req_2")],
    ["something that is not an ApiError", new Error("boom")],
  ])("leaves %s to the error view: it is not about the input", (_case, error) => {
    expect(inputErrors(error, ["name"], "name")).toBeNull();
  });
});
