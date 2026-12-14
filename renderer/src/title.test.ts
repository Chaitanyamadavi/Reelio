import { expect, it } from "vitest"
import { fitTitle } from "./title"

function fixture() {
  const box = { clientWidth: 200, clientHeight: 80 }
  const style = { fontSize: "", overflowWrap: "" }
  const text = {
    style,
    get scrollWidth() {
      return style.overflowWrap === "anywhere" ? box.clientWidth : parseInt(style.fontSize) * 2
    },
    get scrollHeight() { return parseInt(style.fontSize) },
  }
  const measure = () => fitTitle(box as HTMLElement, text as unknown as HTMLElement)
  return { box, style, measure }
}

it("fits the tallest legal title and restores the original size when space grows", () => {
  const { box, style, measure } = fixture()
  measure()
  expect(style.fontSize).toBe("80%")
  expect(style.overflowWrap).toBe("normal")
  box.clientHeight = 150
  measure()
  expect(style.fontSize).toBe("100%")
})

it("keeps words together until an oversized token needs wrapping", () => {
  const { box, style, measure } = fixture()
  box.clientWidth = 126
  measure()
  expect(style.fontSize).toBe("63%")
  expect(style.overflowWrap).toBe("normal")
  box.clientWidth = 40
  measure()
  expect(style.overflowWrap).toBe("anywhere")
  expect(style.fontSize).toBe("80%")
})
