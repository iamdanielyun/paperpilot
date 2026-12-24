import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { createBrowserRouter, RouterProvider } from 'react-router-dom'
import './index.css'
import { Layout } from './components/Layout'
import { About } from './routes/About'
import { Dashboard } from './routes/Dashboard'
import { Evals } from './routes/Evals'
import { Profile } from './routes/Profile'
import { RunDetail, Runs } from './routes/Runs'

// `basename` matches Vite's `base`. GitHub Pages serves this from
// /<repo>/, and index.html is copied to 404.html so deep links resolve:
// Pages returns 404.html, React Router reads the path and renders.
const router = createBrowserRouter(
  [
    {
      path: '/',
      element: <Layout />,
      children: [
        { index: true, element: <Dashboard /> },
        { path: 'runs', element: <Runs /> },
        { path: 'runs/:id', element: <RunDetail /> },
        { path: 'profile', element: <Profile /> },
        { path: 'evals', element: <Evals /> },
        { path: 'about', element: <About /> },
        { path: '*', element: <About /> },
      ],
    },
  ],
  { basename: import.meta.env.BASE_URL.replace(/\/$/, '') },
)

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <RouterProvider router={router} />
  </StrictMode>,
)
