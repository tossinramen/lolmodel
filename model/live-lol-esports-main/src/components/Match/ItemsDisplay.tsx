import { DetailsFrame, Item } from "../types/baseTypes"

import { ITEMS_URL } from "../../utils/LoLEsportsAPI"

type Props = {
    participantId: number,
    lastFrame: DetailsFrame,
    items: Item[],
    patchVersion: string
}

export function ItemsDisplay({ participantId, lastFrame, items, patchVersion }: Props) {
    const lastFrameItems = lastFrame.participants[participantId].items;

    let trinket = -1;
    const itemsID = Array.from(new Set(lastFrameItems)).sort(sortItems);

    if (itemsID[0] !== undefined && (itemsID[0] === 3340 || itemsID[0] === 3363 || itemsID[0] === 3364)) {
        trinket = itemsID.shift() as number;
    }

    const itemsUrlWithPatchVersion = ITEMS_URL.replace(`PATCH_VERSION`, patchVersion)

    return (
        <div className="player-stats-items" key={`${participantId}`}>
            {[...Array(6)].map((x, i) => {

                if (itemsID[i] !== undefined) {
                    let currentItem = items[itemsID[i]]
                    return (
                        <div className="player-stats-item"
                            key={`${participantId}_${i}_${itemsID[i]}`}
                            id={`item_${participantId}_${i}_${itemsID[i]}`}
                            onMouseEnter={() => showItemDescription(`item_${participantId}_${i}_${itemsID[i]}`)}
                            onMouseLeave={() => hideItemDescription(`item_${participantId}_${i}_${itemsID[i]}`)}
                            onTouchStart={() => showItemDescription(`item_${participantId}_${i}_${itemsID[i]}`)}
                            onTouchEnd={() => hideItemDescription(`item_${participantId}_${i}_${itemsID[i]}`)}>
                            <div className="itemDescription">
                                <div className="itemName">{currentItem.name}</div>
                                {formatItemDescription(currentItem)}
                            </div>
                            <img alt="" src={`${itemsUrlWithPatchVersion}${itemsID[i]}.png`} />
                        </div>
                    )
                } else {
                    return (
                        <div className="player-stats-item empty" key={`${participantId}_${i}_${itemsID[i]}`} />
                    )
                }

            })
            }


            {trinket !== -1 ?
                (
                    <div className="player-stats-item">
                        <img alt="" src={`${itemsUrlWithPatchVersion}${trinket}.png`} />
                    </div>
                )
                :
                (
                    <div className="player-stats-item empty" />
                )
            }

        </div>
    );
}

const sortItems = (a: number, b: number) => {
    if (a === 3364 || a === 3363 || a === 3340 || a === 3513) return -1;
    if (b === 3364 || b === 3363 || b === 3340 || a === 3513) return 1;

    return b - a;
}

function formatItemDescription(item: Item) {
    let splitDescription = item.description.split(`<li>`).join(`<br>`).split(`<br>`)
    return splitDescription.map(description => {
        return (
            <div>{description.replaceAll(/<\/\w+>/gi, ``).replaceAll(/<\w+>/gi, ``)}</div>
        )
    })
}

function showItemDescription(elementId: string) {
    $(`#${elementId} .itemDescription`).show()
}

function hideItemDescription(elementId: string) {
    $(`#${elementId} .itemDescription`).hide()
}