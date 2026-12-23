import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { NOTES, SHOW_MS, WhatsNew } from './WhatsNew'

describe('WhatsNew', () => {
  afterEach(() => { localStorage.clear(); vi.useRealTimers() })

  it('shows the newest note once per browser and hides it after 5 seconds', () => {
    vi.useFakeTimers()
    const first = render(<WhatsNew />)
    expect(screen.getByRole('dialog').textContent).toContain(NOTES[0].items[0])
    act(() => { vi.advanceTimersByTime(SHOW_MS - 1) })
    expect(screen.queryByRole('dialog')).not.toBeNull()
    act(() => { vi.advanceTimersByTime(1) })
    expect(screen.queryByRole('dialog')).toBeNull()
    first.unmount()
    render(<WhatsNew />)
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('stays while the pointer is on it, then runs out the time that was left; a click outside closes it', () => {
    vi.useFakeTimers()
    render(<WhatsNew />)
    act(() => { vi.advanceTimersByTime(2000) })
    fireEvent.mouseEnter(screen.getByRole('dialog'))
    act(() => { vi.advanceTimersByTime(20_000) })
    expect(screen.queryByRole('dialog')).not.toBeNull()
    fireEvent.mouseLeave(screen.getByRole('dialog'))
    act(() => { vi.advanceTimersByTime(2999) })
    expect(screen.queryByRole('dialog')).not.toBeNull()
    act(() => { vi.advanceTimersByTime(1) })
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('a click outside the card closes it at once', () => {
    localStorage.clear()
    const { container } = render(<WhatsNew />)
    fireEvent.click(container.querySelector('.wn-back')!)
    expect(screen.queryByRole('dialog')).toBeNull()
  })
})
