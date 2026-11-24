import { Link, Route, Routes } from "react-router";
import { Layout } from "./components/Layout";
import { LibraryPage } from "./pages/LibraryPage";
import { NewSongPage } from "./pages/NewSongPage";
import { SongPage } from "./pages/SongPage";

export function App() {
  return (
    <Layout>
      <Routes>
        <Route path="/" element={<LibraryPage />} />
        <Route path="/nova" element={<NewSongPage />} />
        <Route path="/musicas/:jobId" element={<SongPage />} />
        <Route
          path="*"
          element={
            <div className="card state-card">
              <h2>Página não encontrada</h2>
              <Link className="btn btn-outline" to="/">
                Voltar à biblioteca
              </Link>
            </div>
          }
        />
      </Routes>
    </Layout>
  );
}
