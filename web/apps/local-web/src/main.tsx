import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { ThemeProvider, TimeProvider } from '@caelum/ui'
import './index.css'
import App from './App.tsx'
import { AuthProvider } from './auth.tsx'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <ThemeProvider>
      <AuthProvider>
        <TimeProvider>
          <App />
        </TimeProvider>
      </AuthProvider>
    </ThemeProvider>
  </StrictMode>,
)
