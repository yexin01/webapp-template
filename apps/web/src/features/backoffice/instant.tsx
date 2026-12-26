/** A moment the API answered, in the reader's own words for dates and times. */
export function Instant({ value }: { value: string }) {
  return <time dateTime={value}>{new Date(value).toLocaleString()}</time>;
}
