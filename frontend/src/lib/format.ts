const dateFormatters = new Map<string, Intl.DateTimeFormat>();

function dateFormatter(locale: string): Intl.DateTimeFormat {
  let found = dateFormatters.get(locale);
  if (!found) {
    found = new Intl.DateTimeFormat(locale === "ar" ? "ar-u-nu-latn" : "en-GB", {
      day: "numeric",
      month: "short",
      year: "numeric",
      timeZone: "Asia/Beirut",
    });
    dateFormatters.set(locale, found);
  }
  return found;
}

/** A calendar date in Beirut with Latin digits in both languages (for example "18 Nov 2026" / "18 نوفمبر 2026"). */
export function formatDate(iso: string, locale: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return dateFormatter(locale).format(date);
}
