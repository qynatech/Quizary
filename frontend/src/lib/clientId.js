function createId() {
  if (typeof crypto !== 'undefined' && crypto.randomUUID) return crypto.randomUUID()
  return `${Date.now()}-${Math.random().toString(36).slice(2)}`
}

// Fresh per page load: duplicated tabs copy sessionStorage, which would make
// them share an id and ignore each other's realtime events.
const CLIENT_ID = createId()

export function getClientId() {
  return CLIENT_ID
}

export { CLIENT_ID }
