/** Firebase sign-in, in a chunk of its own: visitors who never sign in never download it. */
import { initializeApp } from 'firebase/app'
import {
  type Auth,
  createUserWithEmailAndPassword,
  getAuth,
  GoogleAuthProvider,
  sendPasswordResetEmail,
  signInWithEmailAndPassword,
  signInWithPopup,
  signOut,
} from 'firebase/auth'
import type { FirebaseConfig } from './api/client'

let auth: Auth | null = null

/** Start Firebase and wait until it knows whether this browser is still signed in. */
export async function start(config: FirebaseConfig): Promise<void> {
  if (auth) return
  const app = initializeApp({
    apiKey: config.api_key,
    authDomain: config.auth_domain,
    projectId: config.project_id,
    appId: config.app_id,
  })
  const started = getAuth(app)
  await started.authStateReady()
  auth = started
}

const current = (): Auth => {
  if (!auth) throw new Error('Sign-in has not started.')
  return auth
}

/** The signed-in account's token, renewed by Firebase when it is about to expire. */
export const idToken = async (): Promise<string | null> =>
  (await auth?.currentUser?.getIdToken()) ?? null

export const email = (): string | null => auth?.currentUser?.email ?? null
export const isSignedIn = (): boolean => Boolean(auth?.currentUser)

export const withGoogle = () => signInWithPopup(current(), new GoogleAuthProvider())
export const withEmail = (address: string, password: string) =>
  signInWithEmailAndPassword(current(), address, password)
export const createAccount = (address: string, password: string) =>
  createUserWithEmailAndPassword(current(), address, password)
export const resetPassword = (address: string) => sendPasswordResetEmail(current(), address)
export const leave = () => signOut(current())
