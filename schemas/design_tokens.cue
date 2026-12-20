package schemas

// Policy-enforced design token registry (Part of #638).
// Peel 1 models `_primitives` -> `semantic` + `layout_primitives`; the component
// tier is deferred to Peel 2. Components may only reference `semantic` tokens;
// `_primitives` is hidden from CUE export so raw palette and scale values never
// leak into UI code.

#OklchColor: =~"^oklch\\(.+\\)$"
#CssLength:  =~"^(0|[0-9]+(\\.[0-9]+)?(rem|px|em))$"
#NonEmpty:   string & !=""

#LayoutPrimitive: "stack" | "cluster" | "sidebar" | "split" | "grid" | "panel" | "inset"

#DesignTokens: {
	_primitives: {
		space: {
			"0":  #CssLength
			"1":  #CssLength
			"2":  #CssLength
			"3":  #CssLength
			"4":  #CssLength
			"5":  #CssLength
			"6":  #CssLength
			"7":  #CssLength
			"8":  #CssLength
			"9":  #CssLength
			"10": #CssLength
			"11": #CssLength
			"12": #CssLength
		}
		neutral: {
			"0":   #OklchColor
			"50":  #OklchColor
			"100": #OklchColor
			"200": #OklchColor
			"300": #OklchColor
			"500": #OklchColor
			"700": #OklchColor
			"900": #OklchColor
			"950": #OklchColor
		}
		accent: {
			pass:    #OklchColor
			fail:    #OklchColor
			abstain: #OklchColor
			info:    #OklchColor
		}
		font: {
			sans: #NonEmpty
			mono: #NonEmpty
		}
		type_scale: {
			xs:   #CssLength
			sm:   #CssLength
			base: #CssLength
			lg:   #CssLength
			xl:   #CssLength
		}
		radius: {
			sm: #CssLength
			md: #CssLength
			lg: #CssLength
		}
	}

	semantic: {
		space: {
			inline:      #CssLength
			tight:       #CssLength
			default:     #CssLength
			loose:       #CssLength
			card_pad:    #CssLength
			section:     #CssLength
			page_gutter: #CssLength
		}
		surface: {
			canvas:   #OklchColor
			panel:    #OklchColor
			elevated: #OklchColor
			inset:    #OklchColor
		}
		ink: {
			primary:   #OklchColor
			secondary: #OklchColor
			muted:     #OklchColor
			inverse:   #OklchColor
		}
		border: {
			subtle:  #OklchColor
			default: #OklchColor
			strong:  #OklchColor
		}
		status: {
			pass:    #OklchColor
			fail:    #OklchColor
			abstain: #OklchColor
			info:    #OklchColor
		}
		radius: {
			sm: #CssLength
			md: #CssLength
			lg: #CssLength
		}
		type: {
			body:    #NonEmpty
			label:   #NonEmpty
			heading: #NonEmpty
			title:   #NonEmpty
			mono:    #NonEmpty
		}
	}

	layout_primitives: {
		allowed:           [...#LayoutPrimitive]
		max_nesting_depth: *3 | (int & >=1 & <=4)
	}
}

design_tokens: #DesignTokens & {
	_primitives: {
		space: {
			"0":  "0"
			"1":  "0.25rem"
			"2":  "0.5rem"
			"3":  "0.75rem"
			"4":  "1rem"
			"5":  "1.25rem"
			"6":  "1.5rem"
			"7":  "1.75rem"
			"8":  "2rem"
			"9":  "2.25rem"
			"10": "2.5rem"
			"11": "2.75rem"
			"12": "3rem"
		}
		neutral: {
			"0":   "oklch(1 0 0)"
			"50":  "oklch(0.985 0.002 247)"
			"100": "oklch(0.965 0.004 247)"
			"200": "oklch(0.915 0.006 247)"
			"300": "oklch(0.840 0.008 247)"
			"500": "oklch(0.550 0.012 247)"
			"700": "oklch(0.360 0.014 247)"
			"900": "oklch(0.210 0.012 247)"
			"950": "oklch(0.145 0.010 247)"
		}
		accent: {
			pass:    "oklch(0.560 0.150 150)"
			fail:    "oklch(0.560 0.200 25)"
			abstain: "oklch(0.660 0.150 85)"
			info:    "oklch(0.550 0.160 250)"
		}
		font: {
			sans: "system-ui, -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif"
			mono: "ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace"
		}
		type_scale: {
			xs:   "0.75rem"
			sm:   "0.875rem"
			base: "1rem"
			lg:   "1.25rem"
			xl:   "1.5rem"
		}
		radius: {
			sm: "0.25rem"
			md: "0.5rem"
			lg: "0.75rem"
		}
	}

	semantic: {
		space: {
			inline:      _primitives.space["1"]
			tight:       _primitives.space["2"]
			default:     _primitives.space["4"]
			loose:       _primitives.space["6"]
			card_pad:    _primitives.space["4"]
			section:     _primitives.space["8"]
			page_gutter: _primitives.space["6"]
		}
		surface: {
			canvas:   _primitives.neutral["50"]
			panel:    _primitives.neutral["100"]
			elevated: _primitives.neutral["0"]
			inset:    _primitives.neutral["200"]
		}
		ink: {
			primary:   _primitives.neutral["950"]
			secondary: _primitives.neutral["700"]
			muted:     _primitives.neutral["500"]
			inverse:   _primitives.neutral["50"]
		}
		border: {
			subtle:  _primitives.neutral["200"]
			default: _primitives.neutral["300"]
			strong:  _primitives.neutral["500"]
		}
		status: {
			pass:    _primitives.accent.pass
			fail:    _primitives.accent.fail
			abstain: _primitives.accent.abstain
			info:    _primitives.accent.info
		}
		radius: {
			sm: _primitives.radius.sm
			md: _primitives.radius.md
			lg: _primitives.radius.lg
		}
		type: {
			body:    "\(_primitives.type_scale.base)/1.5 \(_primitives.font.sans)"
			label:   "600 \(_primitives.type_scale.sm)/1.25 \(_primitives.font.sans)"
			heading: "600 \(_primitives.type_scale.lg)/1.3 \(_primitives.font.sans)"
			title:   "700 \(_primitives.type_scale.xl)/1.2 \(_primitives.font.sans)"
			mono:    "\(_primitives.type_scale.sm)/1.4 \(_primitives.font.mono)"
		}
	}

	layout_primitives: {
		allowed: [
			"stack",
			"cluster",
			"sidebar",
			"split",
			"grid",
			"panel",
			"inset",
		]
		max_nesting_depth: 3
	}
}
