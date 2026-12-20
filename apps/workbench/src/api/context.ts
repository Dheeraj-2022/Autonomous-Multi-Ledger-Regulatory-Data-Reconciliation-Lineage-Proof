/**
 * The ApiClient views read from. The app provides the configured client; tests provide one over
 * a fake fetch. Views never import a client module directly, so nothing can bypass this one door.
 */
import { createContext, useContext } from "react";
import { api, type ApiClient, type Envelope } from "./client";
import { useResource, type Resource } from "./useResource";

export const ApiContext = createContext<ApiClient>(api);

export function useApi(): ApiClient {
  return useContext(ApiContext);
}

/** useResource over the context's client: `useApiResource("runs", (c, s) => c.runs(s))`. */
export function useApiResource<T>(key: string, load: (client: ApiClient, signal: AbortSignal) => Promise<Envelope<T>>): Resource<T> {
  const client = useApi();
  return useResource(`${client.baseUrl}|${key}`, (signal) => load(client, signal));
}
