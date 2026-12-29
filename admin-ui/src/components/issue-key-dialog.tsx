import * as React from "react"
import { useQueryClient } from "@tanstack/react-query"
import { KeyRoundIcon } from "lucide-react"

import { ErrorAlert } from "@/components/error-alert"
import { OneTimeValue } from "@/components/one-time-value"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import {
  Field,
  FieldDescription,
  FieldGroup,
  FieldLabel,
} from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { Spinner } from "@/components/ui/spinner"
import { toast } from "@/components/ui/toast"
import type { IssueKeyInput } from "@/lib/api"
import type { IssuedKey, KeyList } from "@/lib/api-types"
import { DEFAULT_TTL_DAYS, MAX_TTL_DAYS, MIN_TTL_DAYS } from "@/lib/constants"
import { withIssued } from "@/lib/keys"
import { queryKeys } from "@/lib/query"
import { useApi } from "@/session"

const EMPTY_INPUT: IssueKeyInput = {
  owner: "",
  team: "",
  project: "",
  label: "",
  ttlDays: "",
}

const TEXT_FIELDS: {
  name: Exclude<keyof IssueKeyInput, "ttlDays">
  label: string
  required: boolean
}[] = [
  { name: "owner", label: "owner", required: true },
  { name: "team", label: "team", required: true },
  { name: "project", label: "project (선택)", required: false },
  { name: "label", label: "label (선택)", required: false },
]

/** Issue a key; its raw value is shown here once and is gone when the dialog closes. */
export function IssueKeyDialog({
  open,
  onClose,
}: {
  open: boolean
  onClose: () => void
}) {
  const api = useApi()
  const queryClient = useQueryClient()
  const [input, setInput] = React.useState<IssueKeyInput>(EMPTY_INPUT)
  const [pending, setPending] = React.useState(false)
  const [error, setError] = React.useState<unknown>(null)
  const [issued, setIssued] = React.useState<IssuedKey | null>(null)

  function handleOpenChange(next: boolean) {
    if (next || pending) return
    setInput(EMPTY_INPUT)
    setError(null)
    setIssued(null)
    onClose()
  }

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setPending(true)
    setError(null)
    try {
      const result = await api.issueKey(input)
      setIssued(result)
      setInput(EMPTY_INPUT)
      queryClient.setQueriesData<KeyList>(
        { queryKey: queryKeys.keys },
        (list) => list && withIssued(list, result)
      )
      // Announced by kid only; the raw key is on screen, never in the announcement.
      toast.add({ title: `${result.kid} 발급됨`, type: "success" })
      // Not awaited: the value is on screen, and 닫기 must not wait for the list (#114).
      void queryClient.invalidateQueries({ queryKey: queryKeys.keys })
    } catch (caught) {
      setError(caught)
    } finally {
      setPending(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={handleOpenChange} disablePointerDismissal>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>키 발급</DialogTitle>
          <DialogDescription>
            {issued ? (
              <>
                <span className="font-mono">{issued.kid}</span> · {issued.owner}{" "}
                · {issued.team} · 남은 {issued.remaining_days}일
              </>
            ) : (
              "owner·team·project 조합당 활성 키 1개 (교체 유예 중인 키는 별도)"
            )}
          </DialogDescription>
        </DialogHeader>
        {error !== null && <ErrorAlert error={error} />}
        {issued ? (
          <>
            <OneTimeValue label="원문 키" value={issued.secret} />
            <DialogFooter>
              <Button onClick={() => handleOpenChange(false)}>닫기</Button>
            </DialogFooter>
          </>
        ) : (
          <form onSubmit={submit} className="flex flex-col gap-4">
            <FieldGroup>
              {TEXT_FIELDS.map((field) => (
                <Field key={field.name}>
                  <FieldLabel htmlFor={`issue-${field.name}`}>
                    {field.label}
                  </FieldLabel>
                  <Input
                    id={`issue-${field.name}`}
                    value={input[field.name]}
                    required={field.required}
                    autoComplete="off"
                    onChange={(event) =>
                      setInput((previous) => ({
                        ...previous,
                        [field.name]: event.target.value,
                      }))
                    }
                  />
                </Field>
              ))}
              <Field>
                <FieldLabel htmlFor="issue-ttl">ttl_days (선택)</FieldLabel>
                <Input
                  id="issue-ttl"
                  type="number"
                  min={MIN_TTL_DAYS}
                  max={MAX_TTL_DAYS}
                  step={1}
                  value={input.ttlDays}
                  placeholder={String(DEFAULT_TTL_DAYS)}
                  onChange={(event) =>
                    setInput((previous) => ({
                      ...previous,
                      ttlDays: event.target.value,
                    }))
                  }
                />
                <FieldDescription>
                  {MIN_TTL_DAYS}~{MAX_TTL_DAYS}일 · 기본값 {DEFAULT_TTL_DAYS}일
                </FieldDescription>
              </Field>
            </FieldGroup>
            <DialogFooter>
              <Button
                type="button"
                variant="outline"
                onClick={() => handleOpenChange(false)}
                disabled={pending}
              >
                취소
              </Button>
              <Button type="submit" disabled={pending}>
                {pending ? (
                  <Spinner data-icon="inline-start" />
                ) : (
                  <KeyRoundIcon data-icon="inline-start" />
                )}
                발급
              </Button>
            </DialogFooter>
          </form>
        )}
      </DialogContent>
    </Dialog>
  )
}
