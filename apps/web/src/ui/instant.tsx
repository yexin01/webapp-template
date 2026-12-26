/**
 * A moment the API answered, in the reader's own words for dates and times. It belongs in what a page shows once its
 * data is there: a prerendered page would hold the words and the time zone of the machine that built it.
 */
export function Instant({ value }: { value: string }) {
  return <time dateTime={value}>{new Date(value).toLocaleString()}</time>;
}
