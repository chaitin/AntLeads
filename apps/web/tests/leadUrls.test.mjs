import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import ts from 'typescript'

const source = readFileSync(new URL('../src/data/leads.ts', import.meta.url), 'utf8')
const output = ts.transpileModule(source, {
  compilerOptions: {
    module: ts.ModuleKind.ESNext,
    target: ts.ScriptTarget.ES2020,
  },
}).outputText
const leadsData = await import(
  `data:text/javascript;base64,${Buffer.from(output).toString('base64')}`
)
const { normalizeLinkedInUrl, normalizeWebsiteUrl } = leadsData

test('normalizes scheme-less website URLs to absolute https URLs', () => {
  assert.equal(normalizeWebsiteUrl('www.tirolez.com.br'), 'https://www.tirolez.com.br/')
  assert.equal(normalizeWebsiteUrl('  www.tirolez.com.br/contato  '), 'https://www.tirolez.com.br/contato')
  assert.equal(normalizeWebsiteUrl('http://tirolez.com.br'), 'http://tirolez.com.br/')
  assert.equal(normalizeWebsiteUrl('https://www.tirolez.com.br'), 'https://www.tirolez.com.br/')
  assert.equal(normalizeWebsiteUrl('//cdn.example.com/site'), 'https://cdn.example.com/site')
  assert.equal(normalizeWebsiteUrl(''), '')
})

test('rejects non-http external URLs', () => {
  assert.equal(normalizeWebsiteUrl('javascript:alert(1)'), '')
  assert.equal(normalizeWebsiteUrl('mailto:teste@example.com'), '')
})

test('keeps LinkedIn normalization behavior', () => {
  assert.equal(
    normalizeLinkedInUrl('linkedin.com/in/fulano'),
    'https://www.linkedin.com/in/fulano'
  )
})
