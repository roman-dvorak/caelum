import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { ThemeProvider, TimeProvider } from '@caelum/ui'
import './index.css'
import App from './App.tsx'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <ThemeProvider>
      <TimeProvider>
        <App />
      </TimeProvider>
    </ThemeProvider>
  </StrictMode>,
)
