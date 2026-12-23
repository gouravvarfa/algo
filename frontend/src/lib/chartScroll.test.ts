import { describe, expect, it } from 'vitest'
import { noPageZoom } from './chartScroll'

/** True when the browser's own action (here: zooming the whole page) was stopped. */
const stopped = (el: HTMLElement, e: Event) => { el.dispatchEvent(e); return e.defaultPrevented }
const fingers = (n: number) => {
  const e = new Event('touchmove', { bubbles: true, cancelable: true })
  Object.defineProperty(e, 'touches', { value: Array.from({ length: n }, () => ({})) })
  return e
}
const wheel = (ctrlKey: boolean) => new WheelEvent('wheel', { bubbles: true, cancelable: true, ctrlKey, deltaY: ctrlKey ? -4 : 40 })

describe('noPageZoom', () => {
  it('a pinch over a chart never zooms the whole page; one finger and the plain wheel still scroll it', () => {
    const box = document.createElement('div'), canvas = document.createElement('canvas')
    box.appendChild(canvas)
    document.body.appendChild(box)
    const off = noPageZoom(box)
    for (const g of ['gesturestart', 'gesturechange', 'gestureend']) expect(stopped(canvas, new Event(g, { bubbles: true, cancelable: true }))).toBe(true)  // Safari / iPad
    expect(stopped(canvas, fingers(2))).toBe(true)                  // a two-finger pinch
    expect(stopped(canvas, wheel(true))).toBe(true)                 // a trackpad pinch comes as the wheel with Ctrl
    expect(stopped(canvas, fingers(1))).toBe(false)                 // one finger: the page still scrolls
    expect(stopped(canvas, wheel(false))).toBe(false)               // the plain wheel: the page still scrolls

    let chartSaw = 0                                                // the chart itself still gets the pinch and zooms
    canvas.addEventListener('touchmove', () => { chartSaw++ })
    stopped(canvas, fingers(2))
    expect(chartSaw).toBe(1)

    off()                                                           // the chart is gone: nothing is held back any more
    expect(stopped(canvas, fingers(2))).toBe(false)
    expect(stopped(canvas, new Event('gesturestart', { bubbles: true, cancelable: true }))).toBe(false)
    expect(stopped(canvas, wheel(true))).toBe(false)
    box.remove()
  })

  it('outside a chart the page keeps its own pinch zoom', () => {
    const box = document.createElement('div'), other = document.createElement('p')
    document.body.append(box, other)
    const off = noPageZoom(box)
    expect(stopped(other, fingers(2))).toBe(false)
    expect(stopped(other, new Event('gesturestart', { bubbles: true, cancelable: true }))).toBe(false)
    off()
    box.remove(); other.remove()
  })
})
