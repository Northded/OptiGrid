import { useEffect, useState } from "react"
import { createRoot } from "react-dom/client"
import "./style.css"

type Checks = { api: boolean; database: boolean | null; storage: boolean | null }

async function readChecks(signal: AbortSignal): Promise<Checks> {
  const response = await fetch("/api/health/ready", { signal, cache: "no-store" })
  if (response.status !== 200 && response.status !== 503) throw Error("API unavailable")
  const data = await response.json()
  if (typeof data?.database !== "boolean" || typeof data?.storage !== "boolean") {
    throw Error("Invalid health response")
  }
  return { api: true, database: data.database, storage: data.storage }
}

const components = [
  ["api", "Сервер API", "FastAPI", "M8 6 2 12l6 6m8-12 6 6-6 6m-2-15-4 18"],
  ["database", "База данных", "PostgreSQL", "M4 6a8 3 0 1 0 16 0 8 3 0 1 0-16 0v12a8 3 0 0 0 16 0V6M4 12a8 3 0 0 0 16 0"],
  ["storage", "Файловый том", "Запись и чтение", "M2 6a1 1 0 0 1 1-1h6l2 2h10a1 1 0 0 1 1 1v11H2ZM2 10h20"],
] as const

function App() {
  const [revision, setRevision] = useState(0)
  const [checks, setChecks] = useState<Checks>()
  const [time, setTime] = useState<string>()

  useEffect(() => {
    const controller = new AbortController()
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(8000)])
    readChecks(signal)
      .catch(() => ({ api: false, database: null, storage: null }))
      .then(result => {
        if (controller.signal.aborted) return
        setChecks(result)
        setTime(new Date().toLocaleTimeString("ru-RU"))
      })
    return () => controller.abort()
  }, [revision])

  const ready = checks?.api && checks.database && checks.storage
  const summary = !checks ? "Проверка соединения…" : !checks.api ? "Сервер недоступен"
    : ready ? "Все компоненты доступны" : "Обнаружен сбой"

  return <>
    <header>
      <div className="brand"><i aria-hidden="true" />OptiGrid</div>
      <a href="/api/docs">Документация API ↗</a>
    </header>
    <main>
      <div className="heading">
        <h1>Состояние стенда</h1>
        <button disabled={!checks} onClick={() => {
          setChecks(undefined)
          setRevision(revision + 1)
        }}>
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 5v6h-6M20 11a8 8 0 1 0-1 6" /></svg>
          Обновить
        </button>
      </div>
      <section role="status">
        <div className="pattern" aria-hidden="true" />
        <small>Калибровка камер</small>
        <h2>{summary}</h2>
        <span>{checks ? `Последняя проверка в ${time}` : "Запрос к API"}</span>
      </section>
      <ul>
        {components.map(([key, title, detail, path]) => {
          const value = checks?.[key]
          return <li key={key}>
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d={path} /></svg>
            <div><strong>{title}</strong><span>{detail}</span></div>
            <span className="state" data-ok={value}>
              {!checks ? "Проверка" : value == null ? "Нет данных" : value ? "В норме" : "Сбой"}
            </span>
          </li>
        })}
      </ul>
    </main>
  </>
}

createRoot(document.getElementById("root")!).render(<App />)
