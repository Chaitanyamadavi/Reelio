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

