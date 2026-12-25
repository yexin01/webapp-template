// @vitest-environment jsdom
import { act, render } from "@testing-library/react";
import { hydrateRoot } from "react-dom/client";
import { renderToString } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import { accessibilityFindings } from "@/ui/axe.testing";

import { loadSeo, randomText, seeded } from "./site.testing";

afterEach(() => vi.unstubAllEnvs());

/** What must never appear in the block: it ends the element, opens a comment, or ends a line of script source. */
const FORBIDDEN = /[<>&\u2028\u2029]/;
const HOSTILE = [
  "<",
  ">",
  "&",
  '"',
  "'",
  "\\",
  "/",
  "</script>",
  "<!--",
  "<script>",
  "-->",
  "]]>",
  "&amp;",
  "\u2028",
].concat(["\u2029", "\u0000", "\n", "é", "漢", "😀", " ", "a", "u003c", "{", "}"]);

describe("serializeJsonLd", () => {
  it.each([
    "</script><script>alert(1)</script>",
    "<!--<script>",
    'A "quoted" title & more',
    "line\u2028and\u2029paragraph",
    "Crème brûlée, 漢字, 😀",
    "\\u003c is not <",
  ])("writes %j so that it cannot end the block and reads back the same", async (value) => {
    const { serializeJsonLd } = await loadSeo();
    const data = { name: value, [value]: [value] };
    const written = serializeJsonLd(data);
    expect(written).not.toMatch(FORBIDDEN);
    expect(JSON.parse(written)).toEqual(data);
  });

  it("holds that for any value (generated)", async () => {
    const { serializeJsonLd } = await loadSeo();
    const random = seeded(2026);
    for (let i = 0; i < 2000; i += 1) {
      const text = () => randomText(random, HOSTILE, 10);
      const data = { [text()]: text(), list: [text(), { [text()]: text() }], count: i };
      const written = serializeJsonLd(data);
      expect(written).not.toMatch(FORBIDDEN);
      expect(JSON.parse(written)).toEqual(data);
    }
  });
});

describe("siteStructuredData", () => {
  it("describes the organization and the site, at the site's address", async () => {
    const { siteStructuredData } = await loadSeo();
    expect(siteStructuredData()).toEqual({
      "@context": "https://schema.org",
      "@graph": [
        {
          "@type": "Organization",
          "@id": "https://app.example.com/#organization",
          name: "Example App",
          url: "https://app.example.com/",
        },
        {
          "@type": "WebSite",
          "@id": "https://app.example.com/#website",
          name: "Example App",
          url: "https://app.example.com/",
          publisher: { "@id": "https://app.example.com/#organization" },
        },
      ],
    });
  });
});

describe("StructuredData", () => {
  const data = { "@type": "Article", headline: '</script><b>"x"</b> & \u2028' };
  const blocks = (root: ParentNode) => root.querySelectorAll('script[type="application/ld+json"]');

  it("is one element of data in the server's HTML, whose content is the serialized value", async () => {
    const { StructuredData, serializeJsonLd } = await loadSeo();
    const html = renderToString(<StructuredData data={data} />);
    const page = new DOMParser().parseFromString(html, "text/html");
    expect(page.scripts).toHaveLength(1);
    expect(blocks(page)).toHaveLength(1);
    expect(blocks(page)[0]?.textContent).toBe(serializeJsonLd(data));
    expect(JSON.parse(blocks(page)[0]?.textContent ?? "")).toEqual(data);
    expect(html.match(/<\/script>/g)).toHaveLength(1);
  });

  it("stays in the server's HTML while the browser takes the page over, with no mismatch", async () => {
    const { StructuredData } = await loadSeo();
    const container = document.body.appendChild(document.createElement("div"));
    container.innerHTML = renderToString(<StructuredData data={data} />);
    const served = blocks(container)[0];
    const errors: unknown[] = [];
    const root = await act(() =>
      hydrateRoot(container, <StructuredData data={data} />, {
        onRecoverableError: (error) => errors.push(error),
      }),
    );
    expect(blocks(container)).toHaveLength(1);
    expect(blocks(container)[0]).toBe(served);
    expect(errors).toEqual([]);
    act(() => root.unmount());
    container.remove();
  });

  it("is not created by the browser, whose element would be written through innerHTML (Trusted Types)", async () => {
    const { StructuredData } = await loadSeo();
    const { container } = render(<StructuredData data={data} />);
    expect(blocks(container)).toHaveLength(0);
  });

  it("gives a reader nothing to trip over: the page it is served in has no accessibility finding", async () => {
    const { StructuredData } = await loadSeo();
    const page = document.body.appendChild(document.createElement("main"));
    page.innerHTML = renderToString(
      <>
        <h1>A page</h1>
        <StructuredData data={data} />
      </>,
    );
    expect(await accessibilityFindings(page)).toEqual([]);
    page.remove();
  });

  // Why the component waits for the server's element: if React stops doing this, the workaround can go.
  it("would be written through innerHTML by React itself, and this test would see it", () => {
    const real = Object.getOwnPropertyDescriptor(Element.prototype, "innerHTML");
    const written: string[] = [];
    const spy = vi.spyOn(Element.prototype, "innerHTML", "set").mockImplementation(function (
      this: Element,
      value: string,
    ) {
      written.push(value);
      real?.set?.call(this, value);
    });
    const { container } = render(<script type="application/ld+json">{"{}"}</script>);
    spy.mockRestore();
    expect(blocks(container)).toHaveLength(1);
    expect(written).toContain("<script></script>");
  });
});
