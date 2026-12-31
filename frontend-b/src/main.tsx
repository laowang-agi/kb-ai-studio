import React from 'react'
import ReactDOM from 'react-dom/client'
import { createBrowserRouter, RouterProvider } from 'react-router-dom'
import { ToastProvider } from './features/feedback/ToastContext'
import { BackendHealthProvider } from './features/backend/BackendHealthContext'
import { BrandingProvider } from './features/branding/BrandingContext'
import App from './App'
import '@fontsource-variable/noto-sans-sc'
import '@fortawesome/fontawesome-free/css/all.min.css'
import './index.css'

const router = createBrowserRouter([
  {
    path: '*',
    element: (
      <BackendHealthProvider>
        <BrandingProvider>
          <ToastProvider>
            <App />
          </ToastProvider>
        </BrandingProvider>
      </BackendHealthProvider>
    ),
  },
])

ReactDOM.createRoot(document.getElementById('app')!).render(
  <React.StrictMode>
    <RouterProvider router={router} />
  </React.StrictMode>,
)
