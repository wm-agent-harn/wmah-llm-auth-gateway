import * as React from "react"
import { useQuery, useQueryClient } from "@tanstack/react-query"
import {
  CircleAlertIcon,
  EllipsisIcon,
  PlusIcon,
  TriangleAlertIcon,
  UploadIcon,
} from "lucide-react"

import { ConfirmDialog } from "@/components/confirm-dialog"
import { ErrorAlert } from "@/components/error-alert"
import { ModelDialog } from "@/components/model-dialog"
import { ExportLink, PageHeader, RefreshButton } from "@/components/page-header"
import { ModelStatusBadge } from "@/components/status-badge"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Field, FieldLabel } from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { Skeleton } from "@/components/ui/skeleton"
import { Spinner } from "@/components/ui/spinner"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { toast } from "@/components/ui/toast"
import { ApiError, validationProblems } from "@/lib/api"
import type { Model, ModelList } from "@/lib/api-types"
import { JSON_MEDIA_TYPE, MODELS_EXPORT_PATH } from "@/lib/constants"
import { formatCount } from "@/lib/format"
import { pricePeriods, withModel } from "@/lib/models"
import { queryKeys } from "@/lib/query"
import { useApi } from "@/session"

/** What the form was opened for, and which opening it is: each one is a form of its own. */
type FormTarget = { model: Model | null; opening: number }

export function ModelsView() {
  const api = useApi()
  const queryClient = useQueryClient()
  const list = useQuery({
    queryKey: queryKeys.models,
    queryFn: () => api.models(),
  })
  // Both outlive their dialog's `open` by its close animation.
  const [target, setTarget] = React.useState<FormTarget | null>(null)
  const [formOpen, setFormOpen] = React.useState(false)
  const [stopping, setStopping] = React.useState<Model | null>(null)
  const [stopOpen, setStopOpen] = React.useState(false)
  // The model that could not be brought back, until the next thing the operator does.
  const [refused, setRefused] = React.useState<{
    name: string
    error: unknown
  } | null>(null)
  const countRef = React.useRef<HTMLParagraphElement>(null)

  const reload = () =>
    queryClient.invalidateQueries({ queryKey: queryKeys.models })

  /** Shows a write at once, so that the next edit starts from the new revision, and reads the
   * list behind it. */
  function show(model: Model) {
    queryClient.setQueryData<ModelList>(
      queryKeys.models,
      (known) => known && withModel(known, model)
    )
    void reload()
  }

  function openForm(model: Model | null) {
    setRefused(null)
    setTarget((previous) => ({ model, opening: (previous?.opening ?? 0) + 1 }))
    setFormOpen(true)
  }

  async function stop() {
    if (stopping === null) return
    try {
      show(await api.stopModel(stopping.name))
    } catch (caught) {
      void reload()
      throw caught
    }
    toast.add({ title: `${stopping.name} 제공 중지됨`, type: "success" })
  }

  async function resume(model: Model) {
    setRefused(null)
    try {
      show(await api.resumeModel(model.name))
      toast.add({ title: `${model.name} 다시 제공됨`, type: "success" })
    } catch (caught) {
      setRefused({ name: model.name, error: caught })
      void reload()
    }
  }

  const {
    models = [],
    providers = [],
    features = [],
    unreadable = [],
  } = list.data ?? {}
  const now = new Date()
  return (
    <div className="flex flex-col gap-5">
      <PageHeader title="모델">
        <RefreshButton
          onRefresh={() => {
            setRefused(null)
            void list.refetch()
          }}
          fetching={list.isFetching}
        />
        {/* An entry that cannot be read would be missing from the file, so the backend refuses
            to write one. */}
        {models.length > 0 && unreadable.length === 0 && (
          <ExportLink href={MODELS_EXPORT_PATH} label="내보내기" />
        )}
        <Button
          className="pointer-coarse:h-11"
          disabled={providers.length === 0}
          onClick={() => openForm(null)}
        >
          <PlusIcon data-icon="inline-start" />
          모델 추가
        </Button>
      </PageHeader>
      {refused !== null && (
        <ErrorAlert
          error={refused.error}
          about={
            <>
              <span className="font-mono wrap-anywhere">{refused.name}</span>{" "}
              다시 제공 실패 ·{" "}
            </>
          }
        />
      )}
      {list.isPending && <Skeleton className="h-48 w-full" />}
      {list.isError && <ErrorAlert error={list.error} />}
      {list.isSuccess && (
        <>
          {providers.length === 0 && (
            <Alert role="status" data-testid="no-providers">
              <TriangleAlertIcon className="text-status-warn" />
              <AlertTitle>연결된 Provider 없음</AlertTitle>
              <AlertDescription>
                게이트웨이를 시작하거나 다시 시작한 뒤 새로고침하면 모델을
                추가할 수 있습니다.
              </AlertDescription>
            </Alert>
          )}
          {unreadable.length > 0 && (
            <Alert role="status" data-testid="unreadable-models">
              <TriangleAlertIcon className="text-status-warn" />
              <AlertTitle>
                읽을 수 없는 모델 항목 {unreadable.length}개
              </AlertTitle>
              <AlertDescription>
                <span className="font-mono wrap-anywhere">
                  {unreadable.join(", ")}
                </span>{" "}
                · 제공되지 않으며, 지울 때까지 내보낼 수 없습니다. README
                「백업과 복구」를 보세요.
              </AlertDescription>
            </Alert>
          )}
          <p
            ref={countRef}
            tabIndex={-1}
            className="text-sm text-muted-foreground outline-none"
          >
            전체 <span data-testid="model-count">{models.length}</span>개
          </p>
          {models.length > 0 && (
            <div className="card-surface">
              <Table scrollLabel="모델 표">
                <TableHeader>
                  <TableRow>
                    <TableHead>모델</TableHead>
                    <TableHead>Provider</TableHead>
                    <TableHead>상태</TableHead>
                    <TableHead>100만 토큰당 가격</TableHead>
                    <TableHead className="text-right">최대 출력</TableHead>
                    <TableHead>기능</TableHead>
                    <TableHead>
                      <span className="sr-only">작업</span>
                    </TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {models.map((model) => (
                    <ModelRow
                      key={model.name}
                      model={model}
                      connected={providers.includes(model.provider)}
                      now={now}
                      onEdit={() => openForm(model)}
                      onStop={() => {
                        setRefused(null)
                        setStopping(model)
                        setStopOpen(true)
                      }}
                      onResume={() => void resume(model)}
                    />
                  ))}
                </TableBody>
              </Table>
            </div>
          )}
          {models.length === 0 && unreadable.length === 0 && (
            <ImportForm
              onImported={async () => {
                await reload()
                // The table took the form's place, and the focus with it.
                countRef.current?.focus()
              }}
            />
          )}
        </>
      )}
      {target !== null && (
        <ModelDialog
          key={target.opening}
          open={formOpen}
          model={target.model}
          providers={providers}
          features={features}
          onSaved={show}
          onRefused={() => void reload()}
          onClose={() => setFormOpen(false)}
        />
      )}
      <ConfirmDialog
        open={stopOpen}
        title="모델 제공 중지"
        description={
          <>
            <span className="font-mono wrap-anywhere">{stopping?.name}</span>{" "}
            호출이 바로 404로 거절됩니다. 설정과 가격 이력은 남고, 언제든 다시
            제공할 수 있습니다.
          </>
        }
        confirmLabel="제공 중지"
        onConfirm={stop}
        onClose={() => setStopOpen(false)}
      />
    </div>
  )
}

function ModelRow({
  model,
  connected,
  now,
  onEdit,
  onStop,
  onResume,
}: {
  model: Model
  connected: boolean
  now: Date
  onEdit: () => void
  onStop: () => void
  onResume: () => void
}) {
  return (
    <TableRow data-model={model.name}>
      <TableCell className="font-mono">
        {/* A name may be 200 characters long. */}
        <div className="w-max max-w-80 wrap-anywhere whitespace-normal">
          {model.name}
          {model.provider_model !== model.name && (
            <span className="block text-xs text-muted-foreground">
              <span className="sr-only">Provider 쪽 이름 </span>
              {model.provider_model}
            </span>
          )}
        </div>
      </TableCell>
      <TableCell className="font-mono">{model.provider}</TableCell>
      <TableCell>
        <ModelStatusBadge model={model} />
      </TableCell>
      <TableCell className="tabular-nums">
        <CurrentPrice model={model} now={now} />
      </TableCell>
      <TableCell className="text-right tabular-nums">
        {model.max_output_tokens === null
          ? "—"
          : formatCount(model.max_output_tokens)}
      </TableCell>
      <TableCell>
        {model.features?.length ? (
          <span className="font-mono">{model.features.join(", ")}</span>
        ) : (
          "—"
        )}
      </TableCell>
      <TableCell>
        <div className="flex justify-end">
          <DropdownMenu>
            <DropdownMenuTrigger
              render={
                <Button
                  variant="ghost"
                  size="icon-sm"
                  aria-label={`${model.name} 모델 동작`}
                />
              }
            >
              <EllipsisIcon aria-hidden="true" />
            </DropdownMenuTrigger>
            <DropdownMenuContent>
              <DropdownMenuItem onClick={onEdit}>수정</DropdownMenuItem>
              <DropdownMenuSeparator />
              {model.offered ? (
                <DropdownMenuItem onClick={onStop}>제공 중지</DropdownMenuItem>
              ) : (
                <DropdownMenuItem disabled={!connected} onClick={onResume}>
                  다시 제공{!connected && " (Provider 연결 안 됨)"}
                </DropdownMenuItem>
              )}
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </TableCell>
    </TableRow>
  )
}

/** The price that applies now, and the day the next one starts. */
function CurrentPrice({ model, now }: { model: Model; now: Date }) {
  const periods = pricePeriods(model.prices, now)
  const current = periods.find((period) => period.when === "current")
  const next = periods.find((period) => period.when === "upcoming")
  return (
    <>
      {current === undefined
        ? "—"
        : [
            `입력 ${current.input_per_1m}`,
            `캐시 ${current.cached_input_per_1m}`,
            ...(current.cache_write_per_1m
              ? [`캐시 쓰기 ${current.cache_write_per_1m}`]
              : []),
            `출력 ${current.output_per_1m} ${current.currency}`,
          ].join(" · ")}
      {next !== undefined && (
        <span className="block text-xs text-muted-foreground">
          다음 가격 {next.effective_from} (UTC)부터
        </span>
      )}
    </>
  )
}

/** Restores an exported file. Only an empty table takes one, so it stands in the table's place. */
function ImportForm({ onImported }: { onImported: () => Promise<void> }) {
  const api = useApi()
  const inputId = React.useId()
  const inputRef = React.useRef<HTMLInputElement>(null)
  const [file, setFile] = React.useState<File | null>(null)
  const [pending, setPending] = React.useState(false)
  const [error, setError] = React.useState<unknown>(null)
  const problems =
    error instanceof ApiError ? validationProblems(error.body) : []
  // Without a place in the file, the one problem is that it cannot be read at all, or has more
  // problems than the backend lists.
  const placed = problems.some(({ where }) => where !== "")

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (file === null) return
    setPending(true)
    setError(null)
    try {
      const bytes = await file.arrayBuffer().catch(() => {
        throw new Error("파일을 읽을 수 없습니다. 파일을 다시 고르세요.")
      })
      const { imported, not_served } = await api.importModels(bytes)
      toast.add({
        title:
          `모델 ${imported}개 가져옴` +
          (not_served.length > 0
            ? ` · ${not_served.length}개는 Provider 연결 안 됨`
            : ""),
        type: "success",
      })
      await onImported()
    } catch (caught) {
      setError(caught)
      // The browser reads a file only as it was when it was chosen, and says nothing when the
      // same one is chosen again. With none chosen, a corrected file is a new choice.
      setFile(null)
      if (inputRef.current !== null) {
        inputRef.current.value = ""
        inputRef.current.focus()
      }
    } finally {
      setPending(false)
    }
  }

  return (
    <div className="flex flex-col gap-4">
      <form
        onSubmit={submit}
        className="flex flex-col gap-3 card-surface p-4 sm:flex-row sm:items-end"
      >
        <Field className="max-w-md">
          <FieldLabel htmlFor={inputId}>내보낸 모델 파일</FieldLabel>
          <Input
            ref={inputRef}
            id={inputId}
            type="file"
            accept={`.json,${JSON_MEDIA_TYPE}`}
            onChange={(event) => {
              setFile(event.target.files?.[0] ?? null)
              setError(null)
            }}
          />
        </Field>
        <Button
          type="submit"
          variant="outline"
          disabled={file === null || pending}
        >
          {pending ? (
            <Spinner data-icon="inline-start" />
          ) : (
            <UploadIcon data-icon="inline-start" />
          )}
          가져오기
        </Button>
      </form>
      {error !== null && problems.length === 0 && <ErrorAlert error={error} />}
      {problems.length > 0 && (
        <>
          <Alert variant="destructive">
            <CircleAlertIcon />
            <AlertTitle>
              {placed
                ? `파일에 문제 ${problems.length}개`
                : "가져올 수 없는 파일"}{" "}
              · 아무것도 가져오지 않음
            </AlertTitle>
            {placed && (
              <AlertDescription>
                models 뒤의 번호는 파일 안 순서이고 0부터 셉니다.
              </AlertDescription>
            )}
          </Alert>
          <ul
            data-testid="import-problems"
            aria-label="파일의 문제"
            tabIndex={0}
            className="max-h-80 overflow-y-auto card-surface px-4 py-3 text-[0.8rem] outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            {problems.map(({ where, what }, index) => (
              <li key={index} className="py-0.5 wrap-anywhere">
                {where && <span className="font-mono">{where}: </span>}
                {what}
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  )
}
