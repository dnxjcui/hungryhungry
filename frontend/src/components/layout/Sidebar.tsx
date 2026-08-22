import { NavLink } from "react-router-dom";
import "./Sidebar.css";

const NAV_ITEMS = [
  { to: "/", label: "Overview" },
  { to: "/trends", label: "Trends" },
  { to: "/projections", label: "Projections" },
  { to: "/categorization", label: "Categorization" },
  { to: "/income", label: "Income" },
  { to: "/receipts", label: "Receipts" },
  { to: "/link-bank", label: "Link Bank" },
];

export default function Sidebar() {
  return (
    <nav className="sidebar">
      <div className="sidebar-title">HungryHungry</div>
      <ul className="sidebar-nav">
        {NAV_ITEMS.map((item) => (
          <li key={item.to}>
            <NavLink
              to={item.to}
              end={item.to === "/"}
              className={({ isActive }) =>
                `sidebar-link${isActive ? " active" : ""}`
              }
            >
              {item.label}
            </NavLink>
          </li>
        ))}
      </ul>
    </nav>
  );
}
