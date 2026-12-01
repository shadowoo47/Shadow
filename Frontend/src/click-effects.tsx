"use client";
import { useEffect, useRef, useState, type CSSProperties } from "react";
import { gsap } from "gsap";

type Effect = { id: string; x: number; y: number };

// Monotonic counter so two clicks that share a timestamp AND coordinates
// (e.g. the two clicks of a double-click) never collide on the React key.
let effectSeq = 0;

interface Props {
    color?: string;
    interactionMode?: string;
    duration?: number;
    strokeWidth?: number;
    effectSize?: number;
    rotation?: number;
    showLabel?: boolean;
    labelText?: string;
    labelColor?: string;
    labelFont?: CSSProperties;
}

export default function MouseEffects({
    color = "#38e1ff",
    duration = 0.35,
    strokeWidth = 2,
    effectSize = 90,
}: Props) {
    const containerRef = useRef<HTMLDivElement>(null);
    const [snipers, setSnipers] = useState<Effect[]>([]);

    useEffect(() => {
        const handleClick = (e: MouseEvent) => {
            const container = containerRef.current;
            if (!container) return;
            const rect = container.getBoundingClientRect();
            const x = e.clientX - rect.left;
            const y = e.clientY - rect.top;
            const id = `${e.timeStamp}-${Math.round(x)}-${Math.round(y)}-${++effectSeq}`;
            setSnipers((prev) => [...prev, { id, x, y }]);
        };

        document.addEventListener("click", handleClick);
        return () => document.removeEventListener("click", handleClick);
    }, []);

    const svgStyle = (x: number, y: number): CSSProperties => ({
        position: "absolute",
        left: x - effectSize / 2,
        top: y - effectSize / 2,
        width: effectSize,
        height: effectSize,
        pointerEvents: "none",
        overflow: "visible",
    });

    return (
        <div ref={containerRef} style={{ width: "100%", height: "100%", position: "relative", overflow: "visible" }}>
            {snipers.map((sniper) => (
                <div key={sniper.id}>
                    <svg
                        style={svgStyle(sniper.x, sniper.y)}
                        ref={(el) => {
                            if (!el) return;
                            const lines = el.querySelectorAll("line");
                            lines.forEach((line, index) => {
                                const angle = [0, 90, 180, 270][index] * (Math.PI / 180);
                                const centerX = effectSize / 2;
                                const centerY = effectSize / 2;
                                const lineLength = effectSize * 0.2;
                                const startX = centerX + 5 * Math.cos(angle);
                                const startY = centerY - 5 * Math.sin(angle);
                                const endX = centerX + (5 + lineLength) * Math.cos(angle);
                                const endY = centerY - (5 + lineLength) * Math.sin(angle);
                                gsap.set(line, { attr: { x1: startX, y1: startY, x2: endX, y2: endY }, strokeWidth });
                                gsap.timeline()
                                    .to(line, {
                                        attr: { x1: endX, y1: endY, x2: endX, y2: endY },
                                        translateX: (5 + lineLength) * Math.cos(angle),
                                        translateY: -(5 + lineLength) * Math.sin(angle),
                                        duration,
                                        ease: "power2.out",
                                        onComplete: () => setSnipers((prev) => prev.filter((s) => s.id !== sniper.id)),
                                    })
                                    .to(line, { strokeWidth: 0, duration: duration * 0.4, ease: "linear" }, duration * 0.6);
                            });
                        }}
                    >
                        {[0, 90, 180, 270].map((_, index) => (
                            <line key={index} x1={effectSize / 2} y1={effectSize / 2} x2={effectSize / 2} y2={effectSize / 2} stroke={color} strokeWidth={strokeWidth} strokeLinecap="square" />
                        ))}
                    </svg>
                </div>
            ))}
        </div>
    );
}
