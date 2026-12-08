import Link from "next/link";

type BrandMarkProps = {
  href?: string;
};

/** Editorial brand lockup combining the Folioryn emblem and wordmark. */
export default function BrandMark({ href = "/" }: BrandMarkProps) {
  return (
    <Link className="brand" href={href}>
      <img
        src="/brand/folioryn_logo.png?v=2"
        alt=""
        width={46}
        height={46}
        className="brand-logo"
        decoding="async"
      />
      <span>Folioryn</span>
    </Link>
  );
}
