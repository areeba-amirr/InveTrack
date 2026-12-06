/** Client-side validation mirroring backend rules. The server re-validates everything. */

import { z } from 'zod'

export const codeField = (label = 'Code') =>
  z
    .string()
    .trim()
    .min(1, `${label} is required`)
    .max(32, `${label} must be at most 32 characters`)
    .regex(/^[A-Za-z0-9][A-Za-z0-9_-]*$/, 'Use letters, digits, "-" or "_" (no spaces)')

export const locationCodeField = z
  .string()
  .trim()
  .min(1, 'Code is required')
  .max(12, 'At most 12 characters')
  .regex(/^[A-Za-z0-9]+$/, 'Letters and digits only ("-" separates levels automatically)')

export const nameField = (max = 150) => z.string().trim().min(1, 'Name is required').max(max, `At most ${max} characters`)

export const optionalText = (max = 2000) => z.string().max(max, `At most ${max} characters`)

export const optionalEmail = z
  .string()
  .trim()
  .max(254)
  .refine((v) => v === '' || /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(v), 'Enter a valid email address')

export const optionalPhone = z
  .string()
  .trim()
  .max(40)
  .refine((v) => v === '' || /^[0-9+()\-.\s]{3,40}$/.test(v), 'Digits, spaces and + ( ) - . only')

export const passwordField = z
  .string()
  .min(10, 'At least 10 characters')
  .max(128, 'At most 128 characters')
  .refine((v) => /[A-Za-z]/.test(v) && /\d/.test(v), 'Must contain letters and digits')
