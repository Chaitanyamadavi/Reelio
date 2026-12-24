export function seconds(microseconds: number) {
  const remainder = microseconds % 1_000_000
  const fraction = String(remainder).padStart(6, "0").replace(/0+$/, "")
  return `${(microseconds - remainder) / 1_000_000}${fraction ? `.${fraction}` : ""}`
}

export function timestamp(form: FormData, field: string) {
  const value = String(form.get(field) ?? "").trim()
  if (!/^\d+(\.\d{1,6})?$/.test(value)) {
    throw new Error("Enter seconds with up to six decimal places, such as 1.25.")
  }
  const [whole, fraction = ""] = value.split(".")
  const microseconds = Number(whole) * 1_000_000 + Number(fraction.padEnd(6, "0"))
  if (!Number.isSafeInteger(microseconds)) throw new Error("This timestamp is out of range.")
  return microseconds
}


export function formatTimestamp(time: number) {
  const seconds = Math.round(time / 1000) / 1000
  const minutes = Math.floor(seconds / 60)
  return (
    [Math.floor(minutes / 60), minutes % 60, Math.floor(seconds % 60)]
      .map((n) => String(n).padStart(2, "0"))
      .join(":") +
    seconds
      .toFixed(3)
      .slice(-4)
      .replace(/\.?0+$/, "")
  )
}
