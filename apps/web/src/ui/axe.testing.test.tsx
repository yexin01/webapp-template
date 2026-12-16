import { render } from "@testing-library/react";
import axe from "axe-core";

import { accessibilityFindings, RULES_TURNED_OFF } from "./axe.testing";

describe("the accessibility helper", () => {
  it("reports an input without a label: the rule, its help text, and where it is", async () => {
    const { container } = render(<input id="email" />);
    expect(await accessibilityFindings(container)).toEqual([
      "label: Form elements must have labels (#email)",
    ]);
  });

  it("reports each rule once, with every element that breaks it", async () => {
    const { container } = render(
      <>
        <input id="first" />
        <input id="second" />
        <button type="button" />
      </>,
    );
    expect((await accessibilityFindings(container)).sort()).toEqual([
      "button-name: Buttons must have discernible text (button)",
      "label: Form elements must have labels (#first, #second)",
    ]);
  });

  it("reports nothing for markup that passes", async () => {
    const { container } = render(
      <form>
        <label htmlFor="email">Email</label>
        <input id="email" />
        <button type="submit">Send</button>
      </form>,
    );
    expect(await accessibilityFindings(container)).toEqual([]);
  });

  it("does not ask a component for what only a page has", async () => {
    // No landmark, no heading, no skip link, and the test document has no title and no language.
    const { container } = render(<p>Just a paragraph.</p>);
    expect(await accessibilityFindings(container)).toEqual([]);
  });

  it("turns off rules that exist, so that a rule axe renames cannot slip back in unnoticed", () => {
    const known = axe.getRules().map((rule) => rule.ruleId);
    expect(known).toEqual(expect.arrayContaining(RULES_TURNED_OFF));
  });
});
