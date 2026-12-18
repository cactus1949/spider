export async function api(path, data) {
  const response = await fetch(
    '/api/' + path,
    data === undefined
      ? { cache: 'no-store' }
      : {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(data),
        },
  )
  const result = await response.json()
  if (!response.ok)
    throw Object.assign(
      new Error(result.message || 'HTTP ' + response.status),
      {
        code: result.code,
      },
    )
  return result
}

export function today() {
  const d = new Date()
  return [
    d.getFullYear(),
    String(d.getMonth() + 1).padStart(2, '0'),
    String(d.getDate()).padStart(2, '0'),
  ].join('-')
}
