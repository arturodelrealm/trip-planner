import { useEffect, useRef, useState } from 'react'

import { ChatRole } from '../constants'
import { type AssistantAnswer, askAssistant } from '../services/assistant'

export interface AssistantTurn {
  role: ChatRole
  content: string
  /** Sources and notices of an assistant turn. */
  answer?: AssistantAnswer
}

/** One conversation with the assistant, kept in the page: the service stores nothing. */
export function useAssistant(tripId: string) {
  const [turns, setTurns] = useState<AssistantTurn[]>([])
  const [pending, setPending] = useState(false)
  const [tool, setTool] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const controller = useRef<AbortController | null>(null)

  useEffect(() => () => controller.current?.abort(), [])

  async function ask(question: string) {
    const conversation = [...turns, { role: ChatRole.User, content: question }]
    setTurns(conversation)
    setPending(true)
    setTool(null)
    setError(null)
    controller.current = new AbortController()
    let answered = false
    try {
      await askAssistant(
        tripId,
        conversation.map(({ role, content }) => ({ role, content })),
        {
          onTool: setTool,
          onAnswer: (answer) => {
            answered = true
            setTurns([...conversation, { role: ChatRole.Assistant, content: answer.text, answer }])
          },
          onFailure: (failure) => setError(failure.message),
        },
        controller.current.signal,
      )
      if (!answered) setError((current) => current ?? 'The assistant did not answer. Try again.')
    } catch (failure) {
      if (!controller.current.signal.aborted) {
        setError(failure instanceof Error ? failure.message : 'The assistant is unavailable.')
      }
    } finally {
      setPending(false)
      setTool(null)
    }
  }

  return { turns, pending, tool, error, ask }
}
