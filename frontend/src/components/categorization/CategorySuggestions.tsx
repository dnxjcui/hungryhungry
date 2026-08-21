import { useEffect, useState } from "react";
import { apiPost } from "../../api/client";
import "./CategorySuggestions.css";

interface Suggestion {
  name: string;
  parent: string | null;
  children: string[];
}

interface Props {
  onRefresh: () => void;
}

export default function CategorySuggestions({ onRefresh }: Props) {
  const [suggestions, setSuggestions] = useState<Suggestion[]>([]);
  const [loading, setLoading] = useState(false);
  const [fetched, setFetched] = useState(false);

  const fetchSuggestions = async () => {
    setLoading(true);
    try {
      const data = await apiPost<Suggestion[]>("/categories/suggest");
      setSuggestions(data);
    } catch {
      setSuggestions([]);
    }
    setLoading(false);
    setFetched(true);
  };

  useEffect(() => {
    fetchSuggestions();
  }, []);

  const accept = async (s: Suggestion) => {
    if (s.children.length > 0) {
      await apiPost("/categories/with-children", {
        name: s.name,
        children: s.children,
      });
    } else {
      await apiPost("/categories", {
        name: s.name,
        parent_name: s.parent,
      });
    }
    setSuggestions((prev) => prev.filter((x) => x.name !== s.name));
    onRefresh();
  };

  return (
    <section className="suggestions-section">
      <div className="suggestions-header">
        <h2>Suggested Categories</h2>
        <button
          className="suggest-btn"
          onClick={fetchSuggestions}
          disabled={loading}
        >
          {loading ? "Analyzing..." : "Refresh Suggestions"}
        </button>
      </div>

      {suggestions.length > 0 && (
        <div className="suggestions-list">
          {suggestions.map((s) => (
            <div key={s.name} className="suggestion-card">
              <div className="suggestion-info">
                <span className="suggestion-name">{s.name}</span>
                {s.parent && (
                  <span className="suggestion-parent">under {s.parent}</span>
                )}
                {s.children.length > 0 && (
                  <span className="suggestion-children">
                    with: {s.children.join(", ")}
                  </span>
                )}
              </div>
              <button className="accept-btn" onClick={() => accept(s)}>
                Add
              </button>
            </div>
          ))}
        </div>
      )}

      {fetched && suggestions.length === 0 && !loading && (
        <p className="text-muted">No new suggestions.</p>
      )}
    </section>
  );
}
