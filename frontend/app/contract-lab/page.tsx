import { notFound } from "next/navigation";
import { requireAccess } from "@/lib/accessServer";
import ContractLab from "./ContractLab";
import Morning from "./Morning";

export const dynamic = "force-dynamic";
export const metadata = { title: "Contract Lab · Trade Journal" };

export default async function Page({searchParams}: {searchParams: Promise<Record<string,string|string[]|undefined>>}) {
  if (!(await requireAccess()).owner) notFound();
  const {symbol,side,expiry,strike,mode}=await searchParams;
  if(mode==="morning")return <Morning/>;
  const ticker=typeof symbol==="string" && /^[a-z]{1,6}$/i.test(symbol) ? symbol.toUpperCase() : symbol ? "" : "NVDA";
  const date=typeof expiry==="string" && /^\d{4}-\d{2}-\d{2}$/.test(expiry)?expiry:null;
  const price=typeof strike==="string" && +strike>0 && +strike<100000 ? +strike:null;
  return <ContractLab key={JSON.stringify([ticker,date,side,price,mode])} firstPick={mode==="first" || mode==="assisted"} assisted={mode==="assisted"} symbol={ticker} expiry={date}
    side={side==="put"?"put":"call"} strike={price}/>;
}
