/** Presentation identities include the full row, never an attempt ID alone. */
export function keyedRecords<T extends Record<string, unknown>>(data: T[]): (T & {recordKey: string})[] {
  const occurrences = new Map<string, number>();
  return data.map(row => {
    const identity = JSON.stringify(row);
    const occurrence = occurrences.get(identity) ?? 0;
    occurrences.set(identity, occurrence + 1);
    return {...row, recordKey: JSON.stringify([identity, occurrence])};
  });
}
