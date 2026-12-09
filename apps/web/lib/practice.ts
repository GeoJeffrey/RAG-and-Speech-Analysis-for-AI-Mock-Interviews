/** Display helpers for the practice plan (dashboard). */

const DAY_MS = 24 * 60 * 60 * 1000;

/** "Due now", "Due tomorrow", "Due in 5 days" or "Overdue by 2 days", counted in calendar days. */
export function dueLabel(dueAt: string, now: Date = new Date()): string {
  const due = new Date(dueAt);
  const startOf = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const days = Math.round((startOf(due) - startOf(now)) / DAY_MS);
  if (due.getTime() <= now.getTime()) {
    return days <= -1 ? `Overdue by ${-days} day${days === -1 ? "" : "s"}` : "Due now";
  }
  if (days <= 0) return "Due later today";
  if (days === 1) return "Due tomorrow";
  return `Due in ${days} days`;
}

/** "Review 2 of 4, 3 days after the last" */
export function reviewLabel(review: number, total: number, intervalDays: number): string {
  return `Review ${review} of ${total}, ${intervalDays} day${intervalDays === 1 ? "" : "s"} after the last`;
}
