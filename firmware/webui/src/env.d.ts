/// <reference types="vite/client" />
import type { Board, Info, Modem, Wan } from './data/overview'

declare global {
  type Method = 'up' | 'down' | 'redial'
  interface Link {
    labels: Record<string, string>
    read(): Promise<[Modem | null, Wan | null]>
    disabled(method: Method, modem: Modem, wan: Wan, pending: boolean): boolean
    createController(refresh: () => Promise<void>): {
      busy(): boolean
      run(method: Method, modem: Modem, wan: Wan): Promise<boolean>
    }
  }
  interface Rpc {
    declare<M extends 'board' | 'info'>(options: { object: 'system'; method: M; reject: true }):
      () => Promise<M extends 'board' ? Board : Info>
  }
  interface Poll {
    add(fn: () => Promise<void>, seconds: number): void
    remove(fn: () => Promise<void>): void
  }
  const L: {
    loaded: boolean
    url(path: string): string
    require(name: 'rg500l.link'): Promise<Link>
    require(name: 'rpc'): Promise<Rpc>
    require(name: 'poll'): Promise<Poll>
  }
}
