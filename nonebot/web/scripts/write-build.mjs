import { execSync } from 'node:child_process'
import { mkdirSync, writeFileSync } from 'node:fs'

function commit() {
  if (process.env.GITHUB_SHA) return process.env.GITHUB_SHA.slice(0, 12)
  try {
    return execSync('git rev-parse --short HEAD', { stdio: ['ignore', 'pipe', 'ignore'] })
      .toString()
      .trim()
  } catch {
    return 'dev'
  }
}

mkdirSync('dist', { recursive: true })
writeFileSync(
  'dist/build.json',
  `${JSON.stringify({ commit: commit(), built_at: new Date().toISOString() }, null, 2)}\n`,
  'utf8',
)
