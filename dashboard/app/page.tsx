import {redirect} from "next/navigation";
import Simulator from "./simulator";

export const dynamic = "force-dynamic";

export default function Page() {
  if (process.env.AR_PRODUCT_MODE === "live") redirect("/live");
  return <Simulator/>;
}
