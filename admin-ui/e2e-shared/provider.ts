// A stand-in for an OpenAI-compatible provider: it answers every chat completion, and tells
// the tests what reached it.

import { once } from "node:events"
import { createServer, type Server } from "node:http"
import type { AddressInfo } from "node:net"
import { text } from "node:stream/consumers"

import {
  generatedSecret,
  LOOPBACK_HOST,
  type ProviderConnection,
} from "./gateway.ts"

const CALLS_PATH = "/calls"

/** A request as the provider got it. */
export type ProviderCall = {
  path: string
  authorization: string | undefined
  model: unknown
}

export type FakeProvider = ProviderConnection & { server: Server }

/** Serves in this process. The tests run in others, so they read its calls over HTTP. */
export async function startProvider(name: string): Promise<FakeProvider> {
  const calls: ProviderCall[] = []
  const server = createServer(async (request, response) => {
    const path = request.url ?? ""
    let answer: unknown = calls
    if (path !== CALLS_PATH) {
      const { model } = JSON.parse(await text(request)) as { model: unknown }
      calls.push({ path, authorization: request.headers.authorization, model })
      answer = {
        id: "chatcmpl-e2e",
        object: "chat.completion",
        created: 0,
        model,
        choices: [
          {
            index: 0,
            message: { role: "assistant", content: `from ${name}` },
            finish_reason: "stop",
          },
        ],
        usage: { prompt_tokens: 1, completion_tokens: 1, total_tokens: 2 },
      }
    }
    response.setHeader("content-type", "application/json")
    response.end(JSON.stringify(answer))
  })
  server.listen(0, LOOPBACK_HOST)
  await once(server, "listening")
  const { port } = server.address() as AddressInfo
  const url = `http://${LOOPBACK_HOST}:${port}`
  return { name, url, key: generatedSecret(), server }
}

export function stopProvider(provider: FakeProvider): void {
  provider.server.close()
  // The gateway keeps its connections open for the next request.
  provider.server.closeAllConnections()
}

/** Every request the provider has had, oldest first. */
export async function providerCalls(
  provider: ProviderConnection
): Promise<ProviderCall[]> {
  const response = await fetch(`${provider.url}${CALLS_PATH}`)
  return (await response.json()) as ProviderCall[]
}
