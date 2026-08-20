import { useEffect, useState } from "react";
import { apiGet } from "../../api/client";
import type { CategoryBreakdown, CategoryNode } from "../../types";
import CategoryPieChart from "./CategoryPieChart";
import CategoryTree from "./CategoryTree";
import CategorySuggestions from "./CategorySuggestions";
import TransactionBrowser from "./TransactionBrowser";
import "./CategorizationPage.css";

export default function CategorizationPage() {
  const [tree, setTree] = useState<CategoryNode[]>([]);
  const [breakdown, setBreakdown] = useState<CategoryBreakdown[]>([]);
  const [catNames, setCatNames] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);

  const loadData = () => {
    const end = new Date();
    const start = new Date();
    start.setDate(end.getDate() - 30);
    const s = start.toISOString().slice(0, 10);
    const e = end.toISOString().slice(0, 10);

    Promise.all([
      apiGet<CategoryNode[]>("/categories/tree?include_inactive=true"),
      apiGet<CategoryBreakdown[]>(
        `/analytics/category-breakdown?start=${s}&end=${e}`
      ),
      apiGet<string[]>("/categories/names"),
    ]).then(([t, bd, names]) => {
      setTree(t);
      setBreakdown(bd);
      setCatNames(names);
      setLoading(false);
    });
  };

  useEffect(() => {
    loadData();
  }, []);

  if (loading) return <p className="loading-text">Loading...</p>;

  return (
    <div className="categorization-page">
      <h1>Categorization</h1>

      <div className="cat-grid">
        <section className="cat-section">
          <h2>Category Breakdown (30d)</h2>
          <CategoryPieChart data={breakdown} />
        </section>

        <section className="cat-section">
          <h2>Category Tree</h2>
          <p className="tree-hint">
            Click a category to toggle active/inactive. Deactivating
            reassigns items to the parent.
          </p>
          <CategoryTree tree={tree} onRefresh={loadData} />
        </section>
      </div>

      <CategorySuggestions onRefresh={loadData} />

      <TransactionBrowser categories={catNames} />
    </div>
  );
}
