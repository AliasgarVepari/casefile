import { ARCHITECTURE_URL, DISCLAIMER, REPOSITORY_URL } from "../constants";

// The required disclaimer (rule 2 of CLAUDE.md), on every page.
export function Footer() {
  return (
    <footer className="footer">
      <p data-testid="disclaimer">{DISCLAIMER}</p>
      {(REPOSITORY_URL || ARCHITECTURE_URL) && (
        <p className="links">
          {REPOSITORY_URL && <a href={REPOSITORY_URL}>Source code</a>}
          {ARCHITECTURE_URL && <a href={ARCHITECTURE_URL}>Architecture</a>}
        </p>
      )}
    </footer>
  );
}
