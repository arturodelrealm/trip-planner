import { afterEach, describe, expect, it, vi } from 'vitest'

import { askAssistant } from './assistant'

function streamResponse(body: string): Response {
  return new Response(body, { status: 200, headers: { 'Content-Type': 'text/event-stream' } })
}

describe('askAssistant', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('ignores keep-alive pings sent while a turn is slow and still delivers the answer', async () => {
    const answer = { text: 'Harbor Hostel is $340.00 in total.', sources: [], notices: [] }
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        streamResponse(
          'event: tool\ndata: {"tool":"search_offers"}\n\n' +
            ': ping\n\n' +
            `event: answer\ndata: ${JSON.stringify(answer)}\n\n`,
        ),
      ),
    )
    const handlers = { onTool: vi.fn(), onAnswer: vi.fn(), onFailure: vi.fn() }

    await askAssistant('trip-1', [], handlers, new AbortController().signal)

    expect(handlers.onTool).toHaveBeenCalledWith('search_offers')
    expect(handlers.onAnswer).toHaveBeenCalledWith(answer)
    expect(handlers.onFailure).not.toHaveBeenCalled()
  })
})
