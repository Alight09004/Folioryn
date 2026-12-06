import Link from "next/link";

export default function Landing() {
  return <div className="shell">
    <header className="topbar"><Link className="brand" href="/">Folioryn</Link>
      <nav className="topnav" aria-label="Main navigation"><Link href="/login">Sign in</Link><Link className="button" href="/login?mode=register">Create your library</Link></nav>
    </header>
    <main>
      <section className="hero">
        <p className="eyebrow">A private reading workspace</p>
        <h1>Stay close to the story, in every language.</h1>
        <p className="lead">Bring your own books. Read, translate, and explore them with context that stays yours.</p>
        <div className="hero-actions"><Link className="button" href="/login?mode=register">Start an empty library</Link><Link className="button secondary" href="/login">Sign in</Link></div>
      </section>
      <section className="land-strip" aria-label="What you can do">
        <div><h3>Bring a book</h3><p>Upload a TXT, EPUB, text PDF, or DOCX from your own collection.</p></div>
        <div><h3>Keep its context</h3><p>Review names, relationships, and terminology as your translation progresses.</p></div>
        <div><h3>Return to the source</h3><p>Read side by side, search a passage, and follow citations back to the book.</p></div>
      </section>
    </main>
    <footer className="footer">Your library begins empty. Every book in it is one you add.</footer>
  </div>;
}
