import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { AuthProvider, ProtectedRoute } from './auth';
import AuthPage from './pages/AuthPage';
import Workspaces from './pages/Workspaces';
import WorkspaceGate from './pages/WorkspaceGate';
import Overview from './pages/Overview';
import Members from './pages/Members';
import Documents from './pages/Documents';
import Chat from './pages/Chat';
import Analytics from './pages/Analytics';
import Settings from './pages/Settings';

export default function App() {
  return <BrowserRouter><AuthProvider><Routes>
    <Route path="/login" element={<AuthPage key="login" />} />
    <Route path="/register" element={<AuthPage key="register" register />} />
    <Route element={<ProtectedRoute />}>
      <Route path="/workspaces" element={<Workspaces />} />
      <Route path="/workspaces/:workspaceId" element={<WorkspaceGate />}>
        <Route index element={<Overview />} />
        <Route path="members" element={<Members />} />
        <Route path="documents" element={<Documents />} />
        <Route path="chat" element={<Chat />} />
        <Route path="chat/:conversationId" element={<Chat />} />
        <Route path="analytics" element={<Analytics />} />
        <Route path="settings" element={<Settings />} />
      </Route>
    </Route>
    <Route path="*" element={<Navigate to="/workspaces" replace />} />
  </Routes></AuthProvider></BrowserRouter>;
}
