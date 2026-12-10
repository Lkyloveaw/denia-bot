import { inject, type InjectionKey } from 'vue'
import { defaultApi, type Api } from './client'

export const API_KEY: InjectionKey<Api> = Symbol('api')

export function useApi(): Api {
  return inject(API_KEY, defaultApi)
}
