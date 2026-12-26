import { readFileSync } from "node:fs";
import path from "node:path";

import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createRef, useState } from "react";

import { accessibilityFindings } from "./axe.testing";
import { SelectField, type Choices } from "./select-field";

const ignore = () => undefined;
const SIZES: Choices<"" | "small" | "large"> = [
  ["", "Any size"],
  ["small", "Small"],
  ["large", "Large"],
];

describe("SelectField (FE-03, FE-09)", () => {
  it("labels its select, which offers the choices in their order and shows the one that is chosen", () => {
    render(<SelectField label="Size" value="small" onChange={ignore} choices={SIZES} />);
    const select = screen.getByLabelText("Size");
    expect(select.tagName).toBe("SELECT");
    expect(select).toHaveDisplayValue("Small");
    expect(screen.getAllByRole("option").map((option) => option.textContent)).toEqual([
      "Any size",
      "Small",
      "Large",
    ]);
  });

  it("is neither invalid nor described while it has no error", () => {
    render(<SelectField label="Size" value="" onChange={ignore} choices={SIZES} error={null} />);
    const select = screen.getByLabelText("Size");
    expect(select).not.toHaveAttribute("aria-invalid");
    expect(select).not.toHaveAttribute("aria-describedby");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("marks its select invalid, reads the error out when it appears, and makes it the select's description", () => {
    render(<SelectField label="Size" value="" onChange={ignore} choices={SIZES} error="Choose a size." />);
    const select = screen.getByLabelText("Size");
    expect(select).toHaveAttribute("aria-invalid", "true");
    expect(select).toHaveAccessibleDescription("Choose a size.");
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Choose a size.");
    expect(alert).toHaveClass("field-error");
  });

  it("gives each field ids of its own, so two fields' errors never cross", () => {
    render(
      <>
        <SelectField label="First" value="" onChange={ignore} choices={SIZES} error="First is wrong." />
        <SelectField label="Second" value="" onChange={ignore} choices={SIZES} error="Second is wrong." />
      </>,
    );
    expect(screen.getByLabelText("First")).toHaveAccessibleDescription("First is wrong.");
    expect(screen.getByLabelText("Second")).toHaveAccessibleDescription("Second is wrong.");
  });

  it("hands on the value of what is chosen, a number as a number", async () => {
    const chosen = vi.fn();
    function Controlled() {
      const [days, setDays] = useState(7);
      return (
        <SelectField
          label="Lasts"
          value={days}
          onChange={(value) => {
            chosen(value);
            setDays(value);
          }}
          choices={[
            [7, "A week"],
            [30, "A month"],
          ]}
        />
      );
    }
    render(<Controlled />);
    await userEvent.selectOptions(screen.getByLabelText("Lasts"), "A month");
    expect(chosen).toHaveBeenCalledExactlyOnceWith(30);
    expect(screen.getByLabelText("Lasts")).toHaveDisplayValue("A month");
  });

  // What a page's select holds can be changed by more than this app: a browser extension, a translator, a person.
  it("hands on only a value it offered", () => {
    const chosen = vi.fn();
    render(<SelectField label="Size" value="small" onChange={chosen} choices={SIZES} />);
    const select = screen.getByLabelText("Size");
    select.append(new Option("Huge", "huge"));
    fireEvent.change(select, { target: { value: "huge" } });
    expect(chosen).not.toHaveBeenCalled();
    fireEvent.change(select, { target: { value: "large" } });
    expect(chosen).toHaveBeenCalledExactlyOnceWith("large");
  });

  it("gives its select to a caller that moves the focus to it", () => {
    const ref = createRef<HTMLSelectElement>();
    render(<SelectField ref={ref} label="Size" value="" onChange={ignore} choices={SIZES} />);
    ref.current?.focus();
    expect(screen.getByLabelText("Size")).toHaveFocus();
  });

  it("lets each choice read in its own direction: a person may have written its words", () => {
    render(<SelectField label="File" value="1" onChange={ignore} choices={[["1", "דוח.pdf"]]} />);
    expect(screen.getByRole("option", { name: "דוח.pdf" })).toHaveAttribute("dir", "auto");
  });

  // One rule draws both, so that neither is restyled without the other.
  it("looks like a form's text input", () => {
    render(<SelectField label="Size" value="" onChange={ignore} choices={SIZES} />);
    expect(screen.getByLabelText("Size")).toHaveClass("select");
    const stylesheet = readFileSync(path.join(import.meta.dirname, "../app/globals.css"), "utf8");
    expect(stylesheet).toMatch(/\.inline-form input,\s*\.select\s*\{/);
    expect(stylesheet).toMatch(
      /\.inline-form input\[aria-invalid="true"\],\s*\.select\[aria-invalid="true"\]\s*\{/,
    );
  });

  it.each([
    ["without an error", null],
    ["with one", "Choose a size."],
  ])("has no accessibility finding %s", async (_case, error) => {
    const { container } = render(
      <SelectField label="Size" value="" onChange={ignore} choices={SIZES} error={error} />,
    );
    expect(container.querySelector("select")).not.toBeNull();
    expect(await accessibilityFindings(container)).toEqual([]);
  });
});
