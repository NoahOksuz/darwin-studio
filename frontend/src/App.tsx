import { BrowserRouter, Route, Routes } from 'react-router-dom'
import Landing from './landing/Landing'
import { BriefScreen } from './screens/BriefScreen'
import { RunScreen } from './screens/RunScreen'
import { VoteScreen } from './screens/VoteScreen'

// CONTRACT §5 routes. "/" is the landing page, "/new" the idea-only brief.
// /dev plays the synthetic fixture log without a backend (also ?fixture=1 on run routes).
export default function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/" element={<Landing />} />
        <Route path="/new" element={<BriefScreen />} />
        <Route path="/run/:id/:tab?" element={<RunScreen mode="live" />} />
        <Route path="/replay/:id/:tab?" element={<RunScreen mode="replay" />} />
        <Route path="/dev/:tab?" element={<RunScreen mode="fixture" />} />
        <Route path="/vote" element={<VoteScreen />} />
        <Route path="*" element={<BriefScreen />} />
      </Routes>
    </BrowserRouter>
  )
}
