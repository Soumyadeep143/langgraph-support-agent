import React from 'react'
import { createRoot } from 'react-dom/client'

// Fonts are self-hosted and subset by the browser, so there is no third-party
// font request on the critical path.
import '@fontsource-variable/inter'
import '@fontsource-variable/jetbrains-mono'

import './design/tokens.css'
import './design/base.css'
import './design/components.css'
import './design/layout.css'
import './design/views.css'

import App from './App.jsx'

createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
)
