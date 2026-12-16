"use client";

import { useId, type InputHTMLAttributes, type ReactNode } from "react";

import { ApiError, formErrors, isInputError, presentError, type FormErrors } from "@/lib/api/errors";

type InputProps = Omit<
  InputHTMLAttributes<HTMLInputElement>,
  "id" | "value" | "onChange" | "aria-invalid" | "aria-describedby" | "children"
>;

/**
 * A text input with its label and its validation state, the same in every form (FE-03): the label names the
 * input (FE-09), and an error marks it invalid, shows under it, is read out when it appears, and is the input's
 * accessible description. `children` go beside the input, on its row: the form's submit button. Other input
 * attributes (`maxLength`, `autoComplete`) are passed on. The form around it has the class `inline-form`.
 */
export function TextField({
  label,
  value,
  onChange,
  error,
  children,
  ...input
}: InputProps & {
  label: string;
  value: string;
  onChange: (value: string) => void;
  /** What is wrong with the value; null or undefined while nothing is. */
  error?: string | null;
  children?: ReactNode;
}) {
  const inputId = useId();
  const errorId = useId();
  return (
    <>
      <label htmlFor={inputId}>{label}</label>
      <div className="inline-form-row">
        <input
          {...input}
          id={inputId}
          value={value}
          onChange={(event) => onChange(event.target.value)}
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? errorId : undefined}
        />
        {children}
      </div>
      {error && (
        <p id={errorId} className="field-error" role="alert">
          {error}
        </p>
      )}
    </>
  );
}

/** The form's own message: what the server said about a submission that none of the form's fields shows. */
export function FormError({ message }: { message: string | null | undefined }) {
  if (!message) return null;
  return (
    <p className="field-error" role="alert">
      {message}
    </p>
  );
}

/**
 * Where the messages of a rejected submission go, on top of `formErrors` (`lib/api/errors.ts`), or null when
 * the failure is not about what was entered:
 * - an issue the server lists for one of `fields` goes next to that field (the first one for it);
 * - an issue for anything else (a field the form does not have, the body as a whole, a query parameter) goes to
 *   `form`, the form's own message (`FormError`);
 * - an input error that lists no issue (a 409 such as "Name is already taken.", or the server's own check of a
 *   value) goes next to `main`, the field the user can correct, worded as `presentError` words it;
 * - anything else (a network failure, an expired session, a refusal, a server error) is null: show it with
 *   `ErrorState`, which offers what can be done about it (FE-10).
 *
 * Every message it places has text: a field or form shows nothing for an empty one, so a submission would fail
 * in silence. A message the server left empty is replaced by the failure's own, as `presentError` words it, or by
 * its title when that is empty too.
 */
export function inputErrors<F extends string>(
  error: unknown,
  fields: readonly F[],
  main: F,
): FormErrors<F> | null {
  if (!(error instanceof ApiError) || !isInputError(error)) return null;
  const { title, message } = presentError(error);
  const fallback = message.trim() ? message : title;
  const said = (text: string) => (text.trim() ? text : fallback);
  if (error.fieldErrors.length > 0) {
    // formErrors reads the issues of an ApiError: this one's, each with a message that has text.
    const fieldErrors = error.fieldErrors.map((issue) => ({ ...issue, message: said(issue.message) }));
    return formErrors(
      new ApiError(error.status, error.code, error.message, error.requestId, { fieldErrors }),
      fields,
    );
  }
  const onMain: Partial<Record<F, string>> = {};
  onMain[main] = fallback;
  return { fields: onMain, form: null };
}
