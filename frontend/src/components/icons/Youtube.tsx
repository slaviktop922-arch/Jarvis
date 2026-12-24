import type { SVGProps } from 'react';

type YoutubeProps = SVGProps<SVGSVGElement> & {
  size?: number | string;
  color?: string;
};

export function Youtube({ size = 24, color = '#FF0033', ...props }: YoutubeProps) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      width={size}
      height={size}
      viewBox="0 0 24 24"
      role="img"
      aria-label="YouTube"
      {...props}
    >
      <path
        fill={color}
        d="M23.5 6.2a3 3 0 0 0-2.1-2.1C19.5 3.6 12 3.6 12 3.6s-7.5 0-9.4.5A3 3 0 0 0 .5 6.2 31 31 0 0 0 0 12a31 31 0 0 0 .5 5.8 3 3 0 0 0 2.1 2.1c1.9.5 9.4.5 9.4.5s7.5 0 9.4-.5a3 3 0 0 0 2.1-2.1A31 31 0 0 0 24 12a31 31 0 0 0-.5-5.8Z"
      />
      <path fill="#fff" d="m9.6 15.5 6.2-3.5-6.2-3.5v7Z" />
    </svg>
  );
}
